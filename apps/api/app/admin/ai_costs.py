"""The admin panel's AI costs page (tracker row 109): what the AI has cost, from `ai_calls`.

Admin only. Users never see a cost: it is part of the service (Andrew, 2026-12-15).
Months and days are UTC, like the rest of the panel.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from app.admin.db import get_sync_session
from app.admin.guards import Admin, page, require_admin
from app.models import AiCall, Diary, LLMGeneration, User
from app.services.ai_costs import PRICES, PRICES_CHECKED

router = APIRouter()

MONTHS_SHOWN = 12
TOP_DIARIES = 20


@dataclass(frozen=True)
class Totals:
    label: str
    calls: int
    billed: int  # calls that came back with a reply (answered or unusable)
    input_tokens: int
    output_tokens: int
    cost: Decimal
    unpriced: int  # calls whose model has no known price: not in `cost`
    abandoned: int  # calls we stopped waiting for: maybe billed, not in `cost`


@dataclass(frozen=True)
class MonthRow:
    month: str  # "2026-12"
    calls: int
    cost: Decimal
    drafts: int  # AI drafts saved (llm_generations, success)
    per_draft: Decimal | None


@dataclass(frozen=True)
class KindRow:
    purpose: str
    provider: str
    model: str
    answered: int
    unusable: int
    errors: int
    abandoned: int
    input_tokens: int
    output_tokens: int
    cache_tokens: int
    cost: Decimal
    unpriced: int


@dataclass(frozen=True)
class DiaryRow:
    diary: str
    owner: str
    calls: int
    cost: Decimal


@dataclass(frozen=True)
class AiCostReport:
    totals: list[Totals]
    months: list[MonthRow]
    kinds: list[KindRow]
    diaries: list[DiaryRow]
    estimated_calls: int
    estimated_cost: Decimal
    prices_checked: str
    priced_models: list[str]


def _month_start(when: datetime) -> datetime:
    return when.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _months_back(start: datetime, n: int) -> datetime:
    year, month = start.year, start.month - n
    while month < 1:
        year, month = year - 1, month + 12
    return start.replace(year=year, month=month)


def _money(value) -> Decimal:
    return Decimal(value or 0)


def _billed():
    return func.count().filter(AiCall.outcome.in_(("answered", "unusable")))


def _unpriced():
    """Calls of a model with no known price (abandoned calls are counted apart)."""
    return func.count().filter(AiCall.cost_usd.is_(None), AiCall.outcome != "abandoned")


def _abandoned():
    return func.count().filter(AiCall.outcome == "abandoned")


def _totals(db: Session, label: str, since: datetime | None, until: datetime | None) -> Totals:
    stmt: Select = select(
        func.count(),
        _billed(),
        func.coalesce(func.sum(AiCall.input_tokens), 0),
        func.coalesce(func.sum(AiCall.output_tokens), 0),
        func.coalesce(func.sum(AiCall.cost_usd), 0),
        _unpriced(),
        _abandoned(),
    )
    if since is not None:
        stmt = stmt.where(AiCall.created_at >= since)
    if until is not None:
        stmt = stmt.where(AiCall.created_at < until)
    calls, billed, tin, tout, cost, unpriced, abandoned = db.execute(stmt).one()
    return Totals(label, calls, billed, int(tin), int(tout), _money(cost), unpriced, abandoned)


def ai_cost_report(db: Session, now: datetime) -> AiCostReport:
    today = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    this_month = _month_start(now)
    last_month = _months_back(this_month, 1)
    totals = [
        _totals(db, "Today (UTC)", today, None),
        _totals(db, "Last 7 days", now - timedelta(days=7), None),
        _totals(db, "This month", this_month, None),
        _totals(db, "Last month", last_month, this_month),
        _totals(db, "All time", None, None),
    ]

    first = _months_back(this_month, MONTHS_SHOWN - 1)
    month_of = func.to_char(
        func.date_trunc("month", func.timezone("UTC", AiCall.created_at)), "YYYY-MM"
    )
    by_month = {
        m: (calls, _money(cost))
        for m, calls, cost in db.execute(
            select(month_of, func.count(), func.coalesce(func.sum(AiCall.cost_usd), 0))
            .where(AiCall.created_at >= first)
            .group_by(month_of)
        )
    }
    gen_month = func.to_char(
        func.date_trunc("month", func.timezone("UTC", LLMGeneration.created_at)), "YYYY-MM"
    )
    drafts_by_month: dict[str, int] = {
        m: int(n)
        for m, n in db.execute(
            select(gen_month, func.count())
            .where(LLMGeneration.created_at >= first, LLMGeneration.status == "success")
            .group_by(gen_month)
        )
    }
    months = []
    for i in range(MONTHS_SHOWN):
        key = _months_back(this_month, i).strftime("%Y-%m")
        calls, cost = by_month.get(key, (0, Decimal(0)))
        drafts = int(drafts_by_month.get(key, 0))
        if calls == 0 and drafts == 0:
            continue
        per_draft = (cost / drafts).quantize(Decimal("0.0001")) if drafts else None
        months.append(MonthRow(key, calls, cost, drafts, per_draft))

    kind_rows = db.execute(
        select(
            AiCall.purpose,
            AiCall.provider,
            AiCall.model,
            func.count().filter(AiCall.outcome == "answered"),
            func.count().filter(AiCall.outcome == "unusable"),
            func.count().filter(AiCall.outcome == "error"),
            _abandoned(),
            func.coalesce(func.sum(AiCall.input_tokens), 0),
            func.coalesce(func.sum(AiCall.output_tokens), 0),
            func.coalesce(
                func.sum(
                    func.coalesce(AiCall.cache_write_tokens, 0)
                    + func.coalesce(AiCall.cache_read_tokens, 0)
                ),
                0,
            ),
            func.coalesce(func.sum(AiCall.cost_usd), 0),
            _unpriced(),
        )
        .where(AiCall.created_at >= this_month)
        .group_by(AiCall.purpose, AiCall.provider, AiCall.model)
        .order_by(func.coalesce(func.sum(AiCall.cost_usd), 0).desc())
    )
    kinds = [
        KindRow(
            purpose=row[0],
            provider=row[1],
            model=row[2],
            answered=row[3],
            unusable=row[4],
            errors=row[5],
            abandoned=row[6],
            input_tokens=int(row[7]),
            output_tokens=int(row[8]),
            cache_tokens=int(row[9]),
            cost=_money(row[10]),
            unpriced=row[11],
        )
        for row in kind_rows
    ]

    cost_sum = func.coalesce(func.sum(AiCall.cost_usd), 0)
    diaries = [
        DiaryRow(
            diary=name if name is not None else "(deleted diary)",
            owner=email if email is not None else "",
            calls=calls,
            cost=_money(cost),
        )
        for name, email, calls, cost in db.execute(
            select(Diary.name, User.email, func.count(), cost_sum)
            .select_from(AiCall)
            .outerjoin(Diary, Diary.id == AiCall.diary_id)
            .outerjoin(User, User.id == Diary.owner_user_id)
            .where(AiCall.created_at >= this_month)
            .group_by(AiCall.diary_id, Diary.name, User.email)
            .order_by(cost_sum.desc())
            .limit(TOP_DIARIES)
        )
    ]

    est_calls, est_cost = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(case((AiCall.estimated, AiCall.cost_usd), else_=None)), 0),
        ).where(AiCall.estimated.is_(True))
    ).one()

    return AiCostReport(
        totals=totals,
        months=months,
        kinds=kinds,
        diaries=diaries,
        estimated_calls=est_calls,
        estimated_cost=_money(est_cost),
        prices_checked=PRICES_CHECKED,
        priced_models=sorted(PRICES),
    )


def month_cost(db: Session, now: datetime) -> tuple[Decimal, int]:
    """This month's cost and the calls with no known price, for the home page's card."""
    cost, unpriced = db.execute(
        select(func.coalesce(func.sum(AiCall.cost_usd), 0), _unpriced()).where(
            AiCall.created_at >= _month_start(now)
        )
    ).one()
    return _money(cost), unpriced


@router.get("/ai-costs")
def ai_costs_page(
    request: Request,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    report = ai_cost_report(db, datetime.now(UTC))
    return page(request, "ai_costs.html", {"r": report}, admin)
