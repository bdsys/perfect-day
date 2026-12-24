"""Questions on an invitation: the parent's input rules and the question serializers.

Functions here do not commit; routers do.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.text import InputModel
from app.models import Party, PartyPollAnswer, PartyQuestion, PartyQuestionChoice, PartyRsvp

MAX_QUESTIONS = 10
MAX_CHOICES = 10
MIN_CHOICES = 2
MAX_PROMPT = 200
MAX_CHOICE = 100
MAX_TEXT_ANSWER = 500


class QuestionIn(InputModel):
    prompt: str
    kind: Literal["one", "many", "text"]
    choices: list[str] = []


class ChoiceIn(InputModel):
    id: uuid.UUID | None = None
    label: str


class QuestionPatch(InputModel):
    prompt: str | None = None
    choices: list[ChoiceIn] | None = None


class ChoiceOut(BaseModel):
    id: uuid.UUID
    label: str


class QuestionOut(BaseModel):
    id: uuid.UUID
    prompt: str
    kind: str
    choices: list[ChoiceOut]


class PollAnswerOut(BaseModel):
    question_id: uuid.UUID
    choice_ids: list[uuid.UUID]
    text: str | None


class PollAnswerIn(InputModel):
    question_id: uuid.UUID
    choice_ids: list[uuid.UUID] = []
    text: str | None = None


def _invalid() -> HTTPException:
    return HTTPException(status_code=422, detail="invalid_question")


def _clean_prompt(prompt: str) -> str:
    prompt = prompt.strip()
    if not 1 <= len(prompt) <= MAX_PROMPT:
        raise _invalid()
    return prompt


def _clean_labels(labels: list[str]) -> list[str]:
    """Trimmed labels: 2 to 10 of them, each 1 to 100 characters, none repeated."""
    cleaned = [label.strip() for label in labels]
    if not MIN_CHOICES <= len(cleaned) <= MAX_CHOICES:
        raise _invalid()
    if any(not 1 <= len(label) <= MAX_CHOICE for label in cleaned):
        raise _invalid()
    if len({label.casefold() for label in cleaned}) != len(cleaned):
        raise _invalid()
    return cleaned


def questions_out(party: Party) -> list[QuestionOut]:
    return [
        QuestionOut(
            id=q.id,
            prompt=q.prompt,
            kind=q.kind,
            choices=[ChoiceOut(id=c.id, label=c.label) for c in q.choices],
        )
        for q in party.questions
    ]


async def add_question(db: AsyncSession, party: Party, body: QuestionIn) -> PartyQuestion:
    """Add a question at the end. The party row is already locked, so the cap holds."""
    prompt = _clean_prompt(body.prompt)
    if body.kind == "text":
        if body.choices:
            raise _invalid()
        labels: list[str] = []
    else:
        labels = _clean_labels(body.choices)
    if len(party.questions) >= MAX_QUESTIONS:
        raise HTTPException(status_code=409, detail="too_many_questions")
    question = PartyQuestion(
        party_id=party.id,
        position=max((q.position for q in party.questions), default=-1) + 1,
        prompt=prompt,
        kind=body.kind,
        choices=[PartyQuestionChoice(position=i, label=label) for i, label in enumerate(labels)],
    )
    db.add(question)
    await db.flush()
    return question


async def change_question(db: AsyncSession, question: PartyQuestion, body: QuestionPatch) -> None:
    """Reword a question and its choices. A choice sent with its `id` keeps its row (and
    its answers); one without is new; one left out is deleted with its answers."""
    sent = body.model_fields_set
    if body.prompt is not None:
        question.prompt = _clean_prompt(body.prompt)
    if "choices" in sent and body.choices is not None:
        if question.kind == "text":
            raise _invalid()
        labels = _clean_labels([c.label for c in body.choices])
        existing = {c.id: c for c in question.choices}
        ids = [c.id for c in body.choices if c.id is not None]
        if len(set(ids)) != len(ids) or any(i not in existing for i in ids):
            raise _invalid()
        final: list[PartyQuestionChoice] = []
        for position, (given, label) in enumerate(zip(body.choices, labels, strict=True)):
            choice = existing[given.id] if given.id is not None else PartyQuestionChoice()
            choice.label = label
            choice.position = position
            final.append(choice)
        question.choices = final  # delete-orphan removes the ones left out
    await db.flush()


async def load_question(db: AsyncSession, question_id: uuid.UUID) -> PartyQuestion:
    """The question with its choices, or 404 `not_found`."""
    question = (
        await db.execute(
            select(PartyQuestion)
            .where(PartyQuestion.id == question_id)
            .options(selectinload(PartyQuestion.choices))
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if question is None:
        raise HTTPException(status_code=404, detail="not_found")
    return question


def _invalid_poll() -> HTTPException:
    return HTTPException(status_code=422, detail="invalid_poll")


def check_poll(
    party: Party, poll: list[PollAnswerIn]
) -> list[tuple[uuid.UUID, uuid.UUID | None, str | None]]:
    """Check answers against the party's questions (the party row is locked, so they
    cannot change underneath). Returns the (question_id, choice_id, text) rows to store;
    a blank answer stores nothing. 422 `invalid_poll` on any broken rule."""
    questions = {q.id: q for q in party.questions}
    seen: set[uuid.UUID] = set()
    rows: list[tuple[uuid.UUID, uuid.UUID | None, str | None]] = []
    for answer in poll:
        question = questions.get(answer.question_id)
        if question is None or answer.question_id in seen:
            raise _invalid_poll()
        seen.add(answer.question_id)
        text = (answer.text or "").strip()
        if question.kind == "text":
            if answer.choice_ids or len(text) > MAX_TEXT_ANSWER:
                raise _invalid_poll()
            if text:
                rows.append((question.id, None, text))
            continue
        valid = {c.id for c in question.choices}
        if text or len(set(answer.choice_ids)) != len(answer.choice_ids):
            raise _invalid_poll()
        if any(c not in valid for c in answer.choice_ids):
            raise _invalid_poll()
        if question.kind == "one" and len(answer.choice_ids) > 1:
            raise _invalid_poll()
        rows.extend((question.id, c, None) for c in answer.choice_ids)
    return rows


async def save_poll(
    db: AsyncSession,
    rsvp: PartyRsvp,
    rows: list[tuple[uuid.UUID, uuid.UUID | None, str | None]],
) -> None:
    """Replace the RSVP's answers with `rows`. The old rows go first (flushed), because
    the unit of work would otherwise insert before it deletes and hit the unique indexes."""
    rsvp.poll_answers.clear()
    await db.flush()
    rsvp.poll_answers.extend(
        PartyPollAnswer(question_id=q, choice_id=c, text=t) for q, c, t in rows
    )
    await db.flush()


def poll_out(rsvp: PartyRsvp) -> list[PollAnswerOut]:
    """One entry per answered question, in question order, choices in choice order."""
    by_question: dict[uuid.UUID, list[PartyPollAnswer]] = {}
    for a in rsvp.poll_answers:
        by_question.setdefault(a.question_id, []).append(a)
    out: list[PollAnswerOut] = []
    for q in rsvp.party.questions:
        given = by_question.get(q.id)
        if not given:
            continue
        picked = {a.choice_id for a in given}
        out.append(
            PollAnswerOut(
                question_id=q.id,
                choice_ids=[c.id for c in q.choices if c.id in picked],
                text=next((a.text for a in given if a.text is not None), None),
            )
        )
    return out
