"""The one order an entry's photos are listed in, wherever they are listed.

`position` first (nothing sets it today; it is there for a future "move this photo"),
then when each photo was taken, then when it was uploaded. Photos with no time come after
those with one. The id settles what is left, so the order never changes between two reads.

A camera that saves no time zone has its local time stored as if it were UTC (see
`parse_exif`), so photos from two such cameras sort right among themselves, but can sort
hours off against a phone that does save its zone.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.models import Entry, EntryPhoto, Photo

_NO_TIME = datetime.min.replace(tzinfo=UTC)


def _key(link: EntryPhoto) -> tuple:
    photo = link.photo
    return (
        link.position is None,
        link.position or 0,
        photo.taken_at is None,
        photo.taken_at or _NO_TIME,
        photo.created_at,
        photo.id,
    )


def photos_in_order(entry: Entry) -> list[Photo]:
    """The entry's photos that aren't deleted, in order. Needs `entry_photos.photo` loaded."""
    live = [
        link
        for link in entry.entry_photos
        if link.photo is not None and link.photo.deleted_at is None
    ]
    return [link.photo for link in sorted(live, key=_key)]
