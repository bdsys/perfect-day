"""Clears the IP saved with a message to the developers (tracker row 123).

Its use is finding the sender's requests in the server logs, so it is kept as long as
they are: LOG_RETENTION_DAYS. The country, the browser and the message stay.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DeveloperMessage


async def clear_old_message_ips(db: AsyncSession, now: datetime, days: int) -> int:
    """Returns the messages changed. Does not commit."""
    result = await db.execute(
        update(DeveloperMessage)
        .where(
            DeveloperMessage.sender_ip.is_not(None),
            DeveloperMessage.created_at < now - timedelta(days=days),
        )
        .values(sender_ip=None)
    )
    return result.rowcount  # type: ignore[attr-defined]
