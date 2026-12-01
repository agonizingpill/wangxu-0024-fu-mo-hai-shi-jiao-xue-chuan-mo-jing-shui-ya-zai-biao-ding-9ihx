"""Publish, compare and activate immutable pocket-response fit versions."""
from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import acceptance, fit_versions
from domain.assets import hull as require_hull
from domain.contracts import (
    AcceptanceCorrection, AcceptanceReading, ActivationList, CompareRequest, FitPublish,
)

router = APIRouter(tags=["拟合版本与验收"])


def _samples(conn, code, references):
    if references is None:
        rows = fit_versions.calibration_samples(conn, code)
    else:
        rows = fit_versions.calibration_samples(conn, code, references)
        if len(rows) != len(set(references)):
            unknown = ", ".join(sorted(
                set(references) - {row["reference"] for row in rows}))
            raise DomainError(409, f"Unknown calibration references: {unknown}")
    return rows


@router.get("/hulls/{code}/fit-versions")
def versions(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        require_hull(conn, code)
        current = fit_versions.active_or_none(conn, code)
        rows = conn.execute(
            "SELECT * FROM fit_versions WHERE hull=%s ORDER BY id DESC LIMIT 100", (code,),
        ).fetchall()
        return {
            "active": fit_versions.summary(current) if current else None,
            "versions": [fit_versions.summary(row) for row in rows],
        }


@router.post("/hulls/{code}/fit-versions", status_code=201)
def publish(code: str, body: FitPublish, actor=Depends(allow("admin", "operator"))):
    """Freeze the hull's current calibration as a candidate, or seed the very first active fit.

    The first call for a hull establishes the baseline the system is actually using, and is
    stamped active. Every later call freezes a candidate that must pass the held-out gate."""
    with transaction() as conn:
        require_hull(conn, code)
        conn.execute("SELECT 1 FROM model_hulls WHERE code=%s FOR UPDATE", (code,)).fetchone()
        samples = _samples(conn, code, body.references)
        if not fit_versions.active_or_none(conn, code):
            fit = fit_versions.publish(conn, code, samples, actor["username"],
                                       note=body.note or "current fit frozen as baseline")
            fit_versions.activate_initial(conn, fit)
            return fit_versions.summary(fit_versions.get(conn, fit["code"]))
        return fit_versions.summary(
            fit_versions.publish(conn, code, samples, actor["username"], note=body.note))


@router.get("/hulls/{code}/fit-comparisons")
def comparisons(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        require_hull(conn, code)
        rows = conn.execute(
            "SELECT * FROM fit_comparisons WHERE hull=%s ORDER BY id DESC LIMIT 100", (code,),
        ).fetchall()
        return {"comparisons": [fit_versions.comparison_view(conn, row) for row in rows]}


@router.get("/fit-comparisons/{comparison_id}")
def comparison_detail(comparison_id: int, _actor=Depends(allow())):
    with transaction() as conn:
        return fit_versions.comparison_view(conn, fit_versions.comparison(conn, comparison_id))


@router.post("/hulls/{code}/fit-comparisons", status_code=201)
def compare(code: str, body: CompareRequest, actor=Depends(allow("admin", "operator"))):
    """Compare a candidate against the fit currently in use over one held-out batch."""
    with transaction() as conn:
        require_hull(conn, code)
        conn.execute("SELECT 1 FROM model_hulls WHERE code=%s FOR UPDATE", (code,)).fetchone()
        row = fit_versions.compare(conn, code, body.candidate_version, body.batch, actor["username"])
        return fit_versions.comparison_view(conn, row)


@router.get("/acceptance-readings")
def readings(hull: str, batch: str, _actor=Depends(allow())):
    with transaction() as conn:
        return {"readings": acceptance.batch(conn, hull, batch)}


@router.post("/acceptance-readings", status_code=201)
def record_reading(body: AcceptanceReading, actor=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return acceptance.record(conn, body, actor["username"])


@router.patch("/acceptance-readings/{reference}")
def correct_reading(reference: str, body: AcceptanceCorrection,
                    actor=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return acceptance.correct(conn, reference, body, actor["username"])


@router.post("/hulls/{code}/fit-activations")
def activate(code: str, body: ActivationList, actor=Depends(allow("admin"))):
    """Activate versions in submitted order under one hull lock. Each is re-verified against
    whatever fit is live when its turn comes; a later refusal keeps the earlier swaps that
    already happened, since those were valid against the baseline in force at the time."""
    with transaction() as conn:
        require_hull(conn, code)
        conn.execute("SELECT 1 FROM model_hulls WHERE code=%s FOR UPDATE", (code,)).fetchone()
        activated, failed = [], None
        for item in body.activations:
            try:
                activated.append(fit_versions.activate(
                    conn, item.version, item.comparison_id, actor["username"]))
            except fit_versions.ActivationRefused as refusal:
                failed = {"version": item.version, "detail": str(refusal), **refusal.payload}
                break
            except DomainError as exc:
                failed = {"version": item.version, "detail": exc.detail}
                break
        if failed is not None:
            return JSONResponse(status_code=409, content=jsonable_encoder(
                {"activated": activated, "failed": failed}))
        return {"activated": activated}
