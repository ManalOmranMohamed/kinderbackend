from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from deps import get_db, get_current_user
from models import User
from plan_service import (
    PLAN_FREE,
    get_plan_features,
    get_plan_limits,
    get_user_plan,
    validate_plan_value,
)

router = APIRouter(prefix="/subscription", tags=["subscription"])


class SubscriptionInfo(BaseModel):
    plan: str
    limits: dict
    features: dict


class SubscriptionChange(BaseModel):
    plan: str


@router.get("/me", response_model=SubscriptionInfo)
def get_subscription(user: User = Depends(get_current_user)):
    plan = get_user_plan(user)
    return {
        "plan": plan,
        "limits": get_plan_limits(plan),
        "features": get_plan_features(plan),
    }


@router.post("/upgrade", response_model=SubscriptionInfo)
def upgrade_subscription(
    payload: SubscriptionChange,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        plan = validate_plan_value(payload.plan)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid plan")

    user.plan = plan
    db.add(user)
    db.commit()
    db.refresh(user)

    return {
        "plan": plan,
        "limits": get_plan_limits(plan),
        "features": get_plan_features(plan),
    }


@router.post("/cancel", response_model=SubscriptionInfo)
def cancel_subscription(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    user.plan = PLAN_FREE
    db.add(user)
    db.commit()
    db.refresh(user)

    return {
        "plan": PLAN_FREE,
        "limits": get_plan_limits(PLAN_FREE),
        "features": get_plan_features(PLAN_FREE),
    }
