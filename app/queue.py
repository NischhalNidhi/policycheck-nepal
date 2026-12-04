"""The job queue is just the scans table. A job is claimed in one SQL statement and held for 10 minutes."""
from __future__ import annotations

import time

from sqlalchemy import text

from app import config
from app.db import engine

CLAIM_SQL = text("""
UPDATE scan SET status = 'running', step = 'starting', held_until = :hold
WHERE id = (
    SELECT id FROM scan
    WHERE status = 'pending' OR (status = 'running' AND held_until < :now)
    ORDER BY created LIMIT 1
)
RETURNING id
""")


def claim_next() -> str | None:
    now = time.time()
    with engine.begin() as conn:
        row = conn.execute(CLAIM_SQL, {"hold": now + config.JOB_HOLD_SECONDS, "now": now}).first()
    return row[0] if row else None
