from typing import Optional, List
from fastapi import FastAPI, Depends, HTTPException, Header
from pydantic import BaseModel, EmailStr
from sqlalchemy.orm import Session
from datetime import datetime
from jose import jwt, JWTError
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware


from database import engine, SessionLocal, Base
from models import User, ChildProfile
from auth import hash_password, verify_password, create_access_token, create_refresh_token, SECRET_KEY, ALGORITHM

app = FastAPI()
bearer_scheme = HTTPBearer()

@app.on_event("startup")
def on_startup():
    # Create tables when app starts
    Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _iso_z(dt):
    if not dt:
        return None
    s = dt.isoformat()
    # Ensure trailing Z for UTC-like naive datetimes
    if s.endswith("Z") or s.endswith("+00:00"):
        return s
    return s + "Z"


def user_to_json(u: User):
    return {
        "id": u.id,
        "email": u.email,
        "role": u.role,
        "name": u.name,
        "is_active": bool(u.is_active),
        "created_at": _iso_z(u.created_at),
        "updated_at": _iso_z(u.updated_at),
    }


def child_to_json(c: ChildProfile):
    return {
        "id": c.id,
        "parent_id": c.parent_id,
        "name": c.name,
        "created_at": _iso_z(c.created_at),
    }


def decode_bearer(authorization: Optional[str]):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing token")
    token = authorization.replace("Bearer ", "").strip()
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload.get("sub")
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid token")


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
                "confirmPassword": "secret123"
            }
        }


class LoginIn(BaseModel):
    email: EmailStr
    password: str

    class Config:
        schema_extra = {
            "example": {
                "email": "parent@example.com",
                "password": "secret123"
            }
        }


class RefreshIn(BaseModel):
    refresh_token: str


class ChildCreate(BaseModel):
    name: str
    picture_password: List[str]

    class Config:
        schema_extra = {
            "example": {
                "name": "Alice",
                "picture_password": ["cat","dog","apple"]
            }
        }


class ChildLoginIn(BaseModel):
    child_id: int
    picture_password: List[str]

    class Config:
        schema_extra = {
            "example": {
                "child_id": 1,
                "picture_password": ["cat","dog","apple"]
            }
        }


@app.get("/")
def root():
    return {"message": "Backend is running"}


@app.post("/auth/register")
def register(payload: RegisterIn, db: Session = Depends(get_db)):
    try:
        if payload.password != payload.confirmPassword:
            raise HTTPException(status_code=400, detail="Passwords do not match")

        if db.query(User).filter(User.email == payload.email).first():
            raise HTTPException(status_code=400, detail="Email already registered")

        now = datetime.utcnow()
        user = User(
            email=payload.email,
            password_hash=hash_password(payload.password),
            role="parent",
            name=payload.name,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

        return {
            "access_token": create_access_token(str(user.id)),
            "refresh_token": create_refresh_token(str(user.id)),
            "token_type": "bearer",
            "user": user_to_json(user),
        }
    except HTTPException:
        raise
    except Exception as e:
        # Return error detail for debugging (temporary)
        raise HTTPException(status_code=500, detail=f"Register error: {e}")


@app.post("/auth/login")
def login(payload: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    user.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(user)

    return {
        "access_token": create_access_token(str(user.id)),
        "refresh_token": create_refresh_token(str(user.id)),
        "token_type": "bearer",
        "user": user_to_json(user),
    }


@app.post("/auth/refresh")
def refresh(payload: RefreshIn):
    try:
        decoded = jwt.decode(payload.refresh_token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = decoded.get("sub")
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    return {"access_token": create_access_token(str(user_id)), "token_type": "bearer"}


@app.post("/children")
def create_child(
    data: ChildCreate,
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):  # Require parent JWT
    parent_id = decode_bearer(authorization)
    if not parent_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")

    parent = db.query(User).filter(User.id == int(parent_id)).first()
    if not parent:
        raise HTTPException(status_code=404, detail="Parent not found")

    child = ChildProfile(
        parent_id=parent.id,
        name=data.name,
        picture_password=data.picture_password,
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
    # Validate exact order and items
    if stored != payload.picture_password:
        raise HTTPException(status_code=401, detail="Invalid picture password")

    return {"success": True, "child_id": child.id}


@app.get("/auth/me")
def me(authorization: Optional[str] = Header(default=None), db: Session = Depends(get_db)):
    user_id = decode_bearer(authorization)
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")

    user = db.query(User).filter(User.id == int(user_id)).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return {"user": user_to_json(user)}

def get_current_user_id(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
):
    token = credentials.credentials
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload["sub"]
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid token")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8080",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
