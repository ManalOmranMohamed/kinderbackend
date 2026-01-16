from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from auth import hash_password, verify_password
from deps import get_current_user, get_db
from models import User
from serializers import user_to_json

router = APIRouter(tags=["auth"])


class ProfileUpdate(BaseModel):
    name: str


class ChangePassword(BaseModel):
    currentPassword: str
    newPassword: str
    confirmPassword: str


@router.put("/auth/profile")
def update_profile(
    payload: ProfileUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    user.name = payload.name
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"user": user_to_json(user)}


@router.post("/auth/change-password")
def change_password(
    payload: ChangePassword,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if payload.newPassword != payload.confirmPassword:
        raise HTTPException(status_code=400, detail="New password confirmation mismatch")
    if not verify_password(payload.currentPassword, user.password_hash):
        raise HTTPException(status_code=401, detail="Current password is incorrect")

    user.password_hash = hash_password(payload.newPassword)
    db.add(user)
    db.commit()
    return {"success": True}
