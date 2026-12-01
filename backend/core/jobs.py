from fastapi import APIRouter, Depends
from psycopg.types.json import Jsonb

from core.access import allow
from core.db import transaction
from core.errors import DomainError

router = APIRouter(tags=["Worker"])
JOB_FIELDS = "id, kind, status, result, error, fit_version, created_at, completed_at"


def enqueue(conn, kind: str, payload: dict, fit_version: str | None = None) -> dict:
    return conn.execute(
        "INSERT INTO jobs (kind,payload,fit_version) VALUES (%s,%s,%s) RETURNING id, kind, status, fit_version",
        (kind, Jsonb(payload), fit_version),
    ).fetchone()


@router.get("/jobs/{job_id}")
def detail(job_id: int, _user=Depends(allow())):
    with transaction() as conn:
        row = conn.execute(
            f"SELECT {JOB_FIELDS} FROM jobs WHERE id=%s", (job_id,)
        ).fetchone()
    if row is None:
        raise DomainError(404, "Job not found")
    return row
