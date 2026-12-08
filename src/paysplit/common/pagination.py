"""Shared opaque cursor pagination and destination summary schemas (E03)."""

from __future__ import annotations

import base64
import uuid
from datetime import UTC, datetime

from paysplit.common.errors import BadRequestError
from paysplit.common.schemas import BaseResponse


class ExistingRuleSummary(BaseResponse):
    """Summary of an existing non-deleted split rule attached to a destination."""

    id: uuid.UUID
    status: str


def encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    """Encode a (created_at, id) keyset tuple into an opaque URL-safe base64 cursor."""
    ts = created_at if created_at.tzinfo is not None else created_at.replace(tzinfo=UTC)
    raw = f"{ts.isoformat()}|{row_id}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """Decode an opaque cursor into (created_at, id), raising 400 on malformed input."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        ts_str, id_str = decoded.split("|", 1)
        dt = datetime.fromisoformat(ts_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        row_id = uuid.UUID(id_str)
        return dt, row_id
    except (ValueError, UnicodeDecodeError) as exc:
        raise BadRequestError(
            code="INVALID_CURSOR",
            message="Invalid pagination cursor.",
        ) from exc
