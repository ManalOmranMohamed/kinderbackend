from fastapi import APIRouter, Depends, HTTPException

from deps import get_current_user
from models import User
from plan_service import feature_enabled, get_user_plan

router = APIRouter(tags=["features"])
FEATURE_ERROR_CODE = "FEATURE_NOT_AVAILABLE_IN_PLAN"


def _require_feature(user: User, feature_name: str):
    plan = get_user_plan(user)
    if not feature_enabled(plan, feature_name):
        raise HTTPException(
            status_code=403,
            detail={
                "code": FEATURE_ERROR_CODE,
                "message": "Feature not available in your plan",
                "required_feature": feature_name,
                "current_plan": plan,
            },
        )


@router.get("/reports/advanced")
def advanced_reports(user: User = Depends(get_current_user)):
    _require_feature(user, "advanced_reports")
    return {"reports": []}


@router.get("/ai/insights/pro")
def ai_insights_pro(user: User = Depends(get_current_user)):
    _require_feature(user, "ai_insights_pro")
    return {"insights": []}


@router.get("/downloads/offline")
def offline_downloads(user: User = Depends(get_current_user)):
    _require_feature(user, "offline_downloads")
    return {"downloads": []}


@router.get("/parental-rules/smart")
def smart_parental_rules(user: User = Depends(get_current_user)):
    _require_feature(user, "priority_support")
    return {"rules": []}
