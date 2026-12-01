"""Held-out acceptance readings kept deliberately apart from fit calibration rows."""
from core.errors import DomainError
from domain.assets import hull


def _clean(row):
    return {
        "reference": row["reference"], "hull": row["hull"], "batch": row["batch"],
        "fore_g": row["fore_g"], "aft_g": row["aft_g"],
        "fore_gain_mm": float(row["fore_gain_mm"]), "aft_gain_mm": float(row["aft_gain_mm"]),
        "revision": row["revision"], "recorded_by": row["recorded_by"],
        "recorded_at": row["recorded_at"], "corrected_by": row["corrected_by"],
        "corrected_at": row["corrected_at"],
    }


def _fitting_reference(conn, reference):
    return conn.execute(
        "SELECT 1 FROM calibration_pairs WHERE reference=%s", (reference,),
    ).fetchone() is not None


def record(conn, spec, actor):
    hull(conn, spec.hull)
    if not 0 < max(spec.fore_g, spec.aft_g):
        raise DomainError(409, "Acceptance reading needs a positive fore or aft load")
    if _fitting_reference(conn, spec.reference):
        raise DomainError(409, "An acceptance reading cannot reuse a calibration row")
    return _clean(conn.execute(
        """
        INSERT INTO acceptance_readings(
            reference,hull,batch,fore_g,aft_g,fore_gain_mm,aft_gain_mm,recorded_by
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        (spec.reference, spec.hull, spec.batch, spec.fore_g, spec.aft_g,
         spec.fore_gain_mm, spec.aft_gain_mm, actor),
    ).fetchone())


def correct(conn, reference, spec, actor):
    """A correction bumps the revision so every prior comparison over the batch expires."""
    row = conn.execute(
        "SELECT * FROM acceptance_readings WHERE reference=%s FOR UPDATE", (reference,),
    ).fetchone()
    if row is None:
        raise DomainError(404, "Acceptance reading not found")
    if not 0 < max(spec.fore_g, spec.aft_g):
        raise DomainError(409, "Acceptance reading needs a positive fore or aft load")
    return _clean(conn.execute(
        """
        UPDATE acceptance_readings SET fore_g=%s,aft_g=%s,fore_gain_mm=%s,aft_gain_mm=%s,
            revision=revision+1,corrected_by=%s,corrected_at=now()
        WHERE reference=%s RETURNING *
        """,
        (spec.fore_g, spec.aft_g, spec.fore_gain_mm, spec.aft_gain_mm, actor, reference),
    ).fetchone())


def batch(conn, hull_code, batch_code):
    hull(conn, hull_code)
    return [
        _clean(row) for row in conn.execute(
            "SELECT * FROM acceptance_readings WHERE hull=%s AND batch=%s ORDER BY reference",
            (hull_code, batch_code),
        ).fetchall()
    ]
