from typing import Optional, List
import logging
import logging.handlers
from fastapi import FastAPI, Depends, HTTPException, Header
from pydantic import BaseModel, EmailStr
from sqlalchemy import inspect, func
from sqlalchemy.orm import Session
from datetime import datetime, date
from jose import jwt, JWTError
from fastapi.middleware.cors import CORSMiddleware

from database import engine, Base
from models import User, ChildProfile
from auth import hash_password, verify_password, create_access_token, create_refresh_token, SECRET_KEY, ALGORITHM
from deps import decode_bearer, get_db, get_current_user
from plan_service import PLAN_FREE, PLAN_LIMITS, get_user_plan
from serializers import child_to_json, user_to_json
from routers.subscription import router as subscription_router, public_router as subscription_public_router, billing_router as subscription_billing_router
from routers.auth import router as auth_router
from routers.notifications import router as notifications_router
from routers.privacy import router as privacy_router
from routers.content import router as content_router
from routers.support import router as support_router
from routers.features import router as features_router

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('app.log'),
        logging.StreamHandler()
    ]
)

logger = logging.getLogger(__name__)

app = FastAPI()
PREMIUM_PRICE_USD = 10

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=False,
)


@app.on_event("startup")
def on_startup():
    Base.metadata.create_all(bind=engine)
    ensure_user_columns()
    ensure_child_columns()


def ensure_user_columns():
    inspector = inspect(engine)
    if "users" not in inspector.get_table_names():
        return
    columns = {col["name"] for col in inspector.get_columns("users")}
    with engine.begin() as conn:
        if "plan" not in columns:
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN plan TEXT NOT NULL DEFAULT 'FREE'")
            columns.add("plan")
        if "is_premium" in columns and "plan" in columns:
            conn.exec_driver_sql(
                "UPDATE users SET plan = 'PREMIUM' WHERE is_premium = 1 AND (plan IS NULL OR plan = 'FREE')"
            )
        if "token_version" not in columns:
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0")
            columns.add("token_version")


def ensure_child_columns():
    inspector = inspect(engine)
    if "child_profiles" not in inspector.get_table_names():
        return
    columns = {col["name"] for col in inspector.get_columns("child_profiles")}
    with engine.begin() as conn:
        if "date_of_birth" not in columns:
            conn.exec_driver_sql("ALTER TABLE child_profiles ADD COLUMN date_of_birth DATE")


class RegisterIn(BaseModel):
    name: str
    email: EmailStr
    password: str
    confirmPassword: str

    class Config:
        schema_extra = {
            "example": {
                "name": "Parent Name",
                "email": "parent@example.com",
                "password": "secret123",
                "confirmPassword": "secret123",
            }
        }


class LoginIn(BaseModel):
    email: EmailStr
    password: str

    class Config:
        schema_extra = {
            "example": {
                "email": "parent@example.com",
                "password": "secret123",
            }
        }


class RefreshIn(BaseModel):
    refresh_token: str


class ChildCreate(BaseModel):
    name: str
    picture_password: List[str]
    date_of_birth: Optional[date] = None
    parent_email: Optional[EmailStr] = None

    class Config:
        schema_extra = {
            "example": {
                "name": "Alice",
                "picture_password": ["cat", "dog", "apple"],
                "parent_email": "parent@example.com",
            }
        }


class ChildLoginIn(BaseModel):
    child_id: int
    picture_password: List[str]

    class Config:
        schema_extra = {
            "example": {
                "child_id": 1,
                "picture_password": ["cat", "dog", "apple"],
            }
        }


class ChildRegisterIn(BaseModel):
    name: str
    picture_password: List[str]
    date_of_birth: Optional[date] = None
    parent_email: EmailStr

    class Config:
        schema_extra = {
            "example": {
                "name": "Alice",
                "picture_password": ["cat", "dog", "apple"],
                "parent_email": "parent@example.com",
            }
        }


@app.get("/")
def root():
    return {"message": "Backend is running"}


@app.post("/auth/register")
def register(payload: RegisterIn, db: Session = Depends(get_db)):
    try:
        normalized_email = normalize_email(payload.email)
        if payload.password != payload.confirmPassword:
            raise HTTPException(status_code=400, detail="Passwords do not match")

        if db.query(User).filter(func.lower(User.email) == normalized_email).first():
            raise HTTPException(status_code=400, detail="Email already registered")

        now = datetime.utcnow()
        user = User(
            email=normalized_email,
            password_hash=hash_password(payload.password),
            role="parent",
            name=payload.name,
            is_active=True,
            plan=PLAN_FREE,
            created_at=now,
            updated_at=now,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

        return {
            "access_token": create_access_token(str(user.id)),
            "refresh_token": create_refresh_token(str(user.id), user.token_version),
            "token_type": "bearer",
            "user": user_to_json(user),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Register error: {exc}")


@app.post("/auth/login")
def login(payload: LoginIn, db: Session = Depends(get_db)):
    normalized_email = normalize_email(payload.email)
    user = db.query(User).filter(func.lower(User.email) == normalized_email).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    user.updated_at = datetime.utcnow()
    db.add(user)
    db.commit()
    db.refresh(user)

    return {
        "access_token": create_access_token(str(user.id)),
        "refresh_token": create_refresh_token(str(user.id), user.token_version),
        "token_type": "bearer",
        "user": user_to_json(user),
    }


@app.post("/auth/refresh")
def refresh(payload: RefreshIn, db: Session = Depends(get_db)):
    try:
        decoded = jwt.decode(payload.refresh_token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = decoded.get("sub")
        token_version = decoded.get("token_version", 0)
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    user = db.query(User).filter(User.id == int(user_id)).first()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    if int(token_version) != int(getattr(user, "token_version", 0)):
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    return {"access_token": create_access_token(str(user_id)), "token_type": "bearer"}


@app.post("/children")
def create_child(
    data: ChildCreate,
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    parent = _resolve_parent(data.parent_email, authorization, db)
    _enforce_child_limit(parent, db)
    _ensure_unique_child_name(parent, data.name, db)

    child = ChildProfile(
        parent_id=parent.id,
        name=data.name,
        picture_password=data.picture_password,
        date_of_birth=data.date_of_birth,
    )
    db.add(child)
    db.commit()
    db.refresh(child)

    return {"child": child_to_json(child)}


@app.get("/children")
def list_children(
    db: Session = Depends(get_db),
    parent: User = Depends(get_current_user),
):
    children = (
        db.query(ChildProfile)
        .filter(ChildProfile.parent_id == parent.id)
        .all()
    )
    return {"children": [child_to_json(child) for child in children]}


@app.delete("/children/{child_id}")
def delete_child(
    child_id: int,
    db: Session = Depends(get_db),
    parent: User = Depends(get_current_user),
):
    child = db.query(ChildProfile).filter(ChildProfile.id == child_id).first()
    if not child:
        raise HTTPException(status_code=404, detail="Child not found")
    if child.parent_id != parent.id:
        raise HTTPException(status_code=403, detail="Forbidden")

    db.delete(child)
    db.commit()
    return {"success": True}


@app.post("/auth/child/register")
def child_register(payload: ChildRegisterIn, db: Session = Depends(get_db)):
    parent_email = normalize_email(payload.parent_email)
    parent = db.query(User).filter(func.lower(User.email) == parent_email).first()
    if not parent:
        raise HTTPException(status_code=404, detail="Parent not found")

    _enforce_child_limit(parent, db)
    _ensure_unique_child_name(parent, payload.name, db)

    child = ChildProfile(
        parent_id=parent.id,
        name=payload.name,
        picture_password=payload.picture_password,
        date_of_birth=payload.date_of_birth,
    )
    db.add(child)
    db.commit()
    db.refresh(child)

    return {"child": child_to_json(child)}


@app.post("/auth/child/login")
def child_login(payload: ChildLoginIn, db: Session = Depends(get_db)):
    child = db.query(ChildProfile).filter(ChildProfile.id == payload.child_id).first()
    if not child:
        raise HTTPException(status_code=404, detail="Child not found")

    stored = child.picture_password or []
    if stored != payload.picture_password:
        raise HTTPException(status_code=401, detail="Invalid picture password")

    return {"success": True, "child_id": child.id}


@app.get("/auth/me")
def me(user: User = Depends(get_current_user)):
    return {"user": user_to_json(user)}


def _resolve_parent(
    parent_email: Optional[str],
    authorization: Optional[str],
    db: Session,
) -> User:
    if parent_email:
        normalized_email = normalize_email(parent_email)
        parent = db.query(User).filter(func.lower(User.email) == normalized_email).first()
        if not parent:
            raise HTTPException(status_code=404, detail="Parent not found")
        return parent

    parent_id = decode_bearer(authorization)
    if not parent_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")

    parent = db.query(User).filter(User.id == int(parent_id)).first()
    if not parent:
        raise HTTPException(status_code=404, detail="Parent not found")
    return parent


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _enforce_child_limit(parent: User, db: Session):
    plan = get_user_plan(parent)
    limit = PLAN_LIMITS.get(plan)
    if limit is None:
        return
    child_count = (
        db.query(ChildProfile)
        .filter(ChildProfile.parent_id == parent.id)
        .count()
    )
    if child_count >= limit:
        raise HTTPException(
            status_code=402,
            detail={
                "code": "CHILD_LIMIT_REACHED",
                "message": f"Plan limit reached ({limit}). Upgrade to add more children.",
                "plan": plan,
                "limit": limit,
                "current_count": child_count,
                "price_usd": PREMIUM_PRICE_USD,
                "currency": "USD",
            },
        )


def _ensure_unique_child_name(parent: User, name: str, db: Session):
    existing = (
        db.query(ChildProfile)
        .filter(ChildProfile.parent_id == parent.id, ChildProfile.name == name)
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "CHILD_NAME_EXISTS",
                "message": "Child name already exists for this parent.",
            },
        )


app.include_router(subscription_router)
app.include_router(subscription_public_router)
app.include_router(subscription_billing_router)
app.include_router(auth_router)
app.include_router(notifications_router)
app.include_router(privacy_router)
app.include_router(content_router)
app.include_router(support_router)
app.include_router(features_router)

# Ensure database schema is ready even if the startup event is skipped (e.g., some tests).
Base.metadata.create_all(bind=engine)
ensure_user_columns()
ensure_child_columns()
