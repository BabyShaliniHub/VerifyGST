from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class CountsOut(BaseModel):
    total: int
    active: int
    closed: int
    active_priority: int
    with_gap: int


class PriorityCaseOut(BaseModel):
    id: str
    case_number: int
    case_reference: str
    title: str
    status: Literal["open", "in_review", "closed"]
    priority: Literal["low", "medium", "high"]
    updated_at: datetime
    has_gap: bool


class ActivityOut(BaseModel):
    id: str
    occurred_at: datetime
    actor: str
    case_id: str
    case_number: int
    case_reference: str
    case_title: str
    title: str  # the event in plain words
    detail: str | None  # for example the reason for a status change; never note or evidence text


class OverviewOut(BaseModel):
    counts: CountsOut
    priority_cases: list[PriorityCaseOut]
    recent_activity: list[ActivityOut]
