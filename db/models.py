from __future__ import annotations

from pydantic import BaseModel


class FeedEvent(BaseModel):
    id: int
    event_type: str
    job_title: str | None
    company: str | None
    platform: str | None
    message: str | None
    created_at: str
