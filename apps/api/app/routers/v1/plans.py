"""The plans, for anyone: the plans page is public."""

from __future__ import annotations

from fastapi import APIRouter

from app.services.plan_view import PublicPlanOut, public_plans

router = APIRouter(tags=["plans"])


@router.get("/plans", response_model=list[PublicPlanOut])
async def list_plans() -> list[PublicPlanOut]:
    return public_plans()
