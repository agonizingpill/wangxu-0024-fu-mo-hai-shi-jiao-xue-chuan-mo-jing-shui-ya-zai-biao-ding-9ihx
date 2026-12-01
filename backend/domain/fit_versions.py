"""Immutable pocket-response fit versions, held-out acceptance and activation gates."""
from hashlib import sha256
import json

import numpy as np

from core.errors import DomainError
from domain.pocket_response import learn

ACTIVE = "active"
CANDIDATE = "candidate"
RETIRED = "retired"


class ActivationRefused(Exception):
    """A business refusal that still commits the recomputed comparison behind it."""

    def __init__(self, detail, **payload):
        super().__init__(detail)
        self.detail = detail
        self.payload = payload


def next_code(conn):
    return conn.execute(
        "SELECT 'FIT-' || lpad(nextval('fit_version_seq')::text, 4, '0') AS code"
    ).fetchone()["code"]


def _coefficients(row):
    return np.array([
        [float(row["fore_gain_per_fore_kg"]), float(row["fore_gain_per_aft_kg"])],
        [float(row["aft_gain_per_fore_kg"]), float(row["aft_gain_per_aft_kg"])],
    ])


def coefficients(row):
    return _coefficients(row)


def summary(row):
    return {
        "version": row["code"], "hull": row["hull"], "status": row["status"],
        "calibration_rows": row["calibration_rows"], "calibration_sha256": row["calibration_sha256"],
        "response_mm_per_kg": _coefficients(row).round(5).tolist(),
        "combined_residual_mm": float(row["combined_residual_mm"]),
        "created_by": row["created_by"], "created_at": row["created_at"],
        "activated_at": row["activated_at"], "retired_at": row["retired_at"], "note": row["note"],
    }


def get(conn, code):
    row = conn.execute("SELECT * FROM fit_versions WHERE code=%s", (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Fit version not found")
    return row


def active_or_none(conn, hull_code):
    return conn.execute(
        "SELECT * FROM fit_versions WHERE hull=%s AND status='active'", (hull_code,),
    ).fetchone()


def active(conn, hull_code):
    row = active_or_none(conn, hull_code)
    if row is None:
        raise DomainError(409, "No active fit version for this hull")
    return row


def samples_of(conn, version_id):
    return conn.execute(
        "SELECT reference FROM fit_version_samples WHERE fit_version_id=%s ORDER BY reference",
        (version_id,),
    ).fetchall()


def calibration_samples(conn, hull_code, references=None):
    query = ("SELECT reference,fore_g,aft_g,fore_gain_mm,aft_gain_mm FROM calibration_pairs "
             "WHERE hull=%s")
    params = [hull_code]
    if references is not None:
        query += " AND reference=ANY(%s)"
        params.append(list(references))
    return conn.execute(query + " ORDER BY reference", params).fetchall()


def ensure_baseline(conn, hull_code, actor):
    """Seed the current calibration as the first immutable, active fit."""
    existing = active_or_none(conn, hull_code)
    if existing:
        return existing
    samples = calibration_samples(conn, hull_code)
    if not samples:
        raise DomainError(409, "No calibration rows to establish a baseline fit")
    version = publish(conn, hull_code, samples, actor, note="current fit frozen as baseline")
    activate_initial(conn, version)
    return get(conn, version["code"])


def activate_initial(conn, version):
    """The very first fit for a hull is the version already in use, not a candidate."""
    if active_or_none(conn, version["hull"]):
        raise DomainError(409, "A baseline fit is already active for this hull")
    conn.execute(
        "UPDATE fit_versions SET status='active', activated_at=now() WHERE id=%s", (version["id"],),
    )


def publish(conn, hull_code, samples, actor, note=None):
    """Freeze a nonnegative fit together with the exact calibration rows behind it."""
    response, report = learn(samples)
    code = next_code(conn)
    row = conn.execute(
        """
        INSERT INTO fit_versions(
            code,hull,status,calibration_rows,calibration_sha256,
            fore_gain_per_fore_kg,fore_gain_per_aft_kg,aft_gain_per_fore_kg,aft_gain_per_aft_kg,
            combined_residual_mm,note,created_by
        ) VALUES (%s,%s,'candidate',%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        (code, hull_code, report["calibration_rows"], report["calibration_sha256"],
         float(response[0][0]), float(response[0][1]), float(response[1][0]), float(response[1][1]),
         report["combined_residual_mm"], note, actor),
    ).fetchone()
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO fit_version_samples(fit_version_id,reference) VALUES (%s,%s)",
            [(row["id"], sample["reference"]) for sample in samples],
        )
    return row


def predict(row, fore_g, aft_g):
    return _coefficients(row) @ (np.array([float(fore_g), float(aft_g)]) / 1000.0)


def readings_digest(readings):
    payload = [
        {"reference": r["reference"], "revision": r["revision"], "fore_g": r["fore_g"],
         "aft_g": r["aft_g"], "fore_gain_mm": float(r["fore_gain_mm"]),
         "aft_gain_mm": float(r["aft_gain_mm"])}
        for r in sorted(readings, key=lambda r: r["reference"])
    ]
    return sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _tally(version, readings):
    fore_errors, aft_errors, detail = [], [], []
    for reading in readings:
        predicted = predict(version, reading["fore_g"], reading["aft_g"])
        fore_error = abs(float(predicted[0]) - float(reading["fore_gain_mm"]))
        aft_error = abs(float(predicted[1]) - float(reading["aft_gain_mm"]))
        fore_errors.append(fore_error)
        aft_errors.append(aft_error)
        detail.append({
            "reference": reading["reference"], "revision": reading["revision"],
            "fore_g": reading["fore_g"], "aft_g": reading["aft_g"],
            "observed_fore_mm": float(reading["fore_gain_mm"]),
            "observed_aft_mm": float(reading["aft_gain_mm"]),
            "predicted_fore_mm": round(float(predicted[0]), 5),
            "predicted_aft_mm": round(float(predicted[1]), 5),
            "fore_error_mm": round(fore_error, 6), "aft_error_mm": round(aft_error, 6),
        })
    return max(fore_errors), max(aft_errors), detail


def evaluate(baseline, candidate, readings):
    """Worst per-end error; the candidate wins only if no end grows and one end shrinks."""
    base_fore, base_aft, base_detail = _tally(baseline, readings)
    cand_fore, cand_aft, cand_detail = _tally(candidate, readings)
    fore_not_worse = cand_fore <= base_fore
    aft_not_worse = cand_aft <= base_aft
    one_end_improved = cand_fore < base_fore or cand_aft < base_aft
    return {
        "baseline_fore_max_mm": base_fore, "baseline_aft_max_mm": base_aft,
        "candidate_fore_max_mm": cand_fore, "candidate_aft_max_mm": cand_aft,
        "fore_not_worse": fore_not_worse, "aft_not_worse": aft_not_worse,
        "one_end_improved": one_end_improved,
        "passed": fore_not_worse and aft_not_worse and one_end_improved,
        "detail": {"baseline": base_detail, "candidate": cand_detail},
    }


def batch_readings(conn, hull_code, batch):
    return conn.execute(
        "SELECT reference,revision,fore_g,aft_g,fore_gain_mm,aft_gain_mm FROM acceptance_readings "
        "WHERE hull=%s AND batch=%s ORDER BY reference", (hull_code, batch),
    ).fetchall()


def comparison(conn, comparison_id):
    row = conn.execute("SELECT * FROM fit_comparisons WHERE id=%s", (comparison_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Fit comparison not found")
    return row


def fresh(conn, comparison_row):
    """A comparison expires the moment any of its held-out readings is revised."""
    readings = batch_readings(conn, comparison_row["hull"], comparison_row["acceptance_batch"])
    return readings_digest(readings) == comparison_row["readings_digest"]


def comparison_view(conn, row):
    baseline = get(conn, row["baseline_version"])
    candidate = get(conn, row["candidate_version"])
    current = active_or_none(conn, row["hull"])
    stale = not fresh(conn, row)
    return {
        "id": row["id"], "hull": row["hull"], "acceptance_batch": row["acceptance_batch"],
        "acceptance_rows": row["acceptance_rows"], "readings_digest": row["readings_digest"],
        "baseline_version": row["baseline_version"], "candidate_version": row["candidate_version"],
        "baseline_response_mm_per_kg": summary(baseline)["response_mm_per_kg"],
        "candidate_response_mm_per_kg": summary(candidate)["response_mm_per_kg"],
        "baseline_fore_max_mm": float(row["baseline_fore_max_mm"]),
        "baseline_aft_max_mm": float(row["baseline_aft_max_mm"]),
        "candidate_fore_max_mm": float(row["candidate_fore_max_mm"]),
        "candidate_aft_max_mm": float(row["candidate_aft_max_mm"]),
        "fore_not_worse": row["fore_not_worse"], "aft_not_worse": row["aft_not_worse"],
        "one_end_improved": row["one_end_improved"], "passed": row["passed"],
        "stale": stale, "voided_reason": row["voided_reason"],
        "superseded_by": row["superseded_by"],
        "usable": row["voided_reason"] is None and not stale,
        "detail": row["detail"],
        "created_by": row["created_by"], "created_at": row["created_at"],
        "candidate_status": candidate["status"],
        "is_current_baseline": current is not None and current["code"] == row["baseline_version"],
    }


def _store(conn, hull_code, baseline, candidate, batch, readings, verdict, actor, supersedes=None):
    baseline_refs = {r["reference"] for r in samples_of(conn, baseline["id"])}
    candidate_refs = {r["reference"] for r in samples_of(conn, candidate["id"])}
    digest = readings_digest(readings)
    detail = {
        "criteria": {
            "rule": "neither end's worst absolute error may grow and at least one end must shrink",
            "fore_not_worse": verdict["fore_not_worse"], "aft_not_worse": verdict["aft_not_worse"],
            "one_end_improved": verdict["one_end_improved"],
            "passed": verdict["passed"],
        },
        "readings": verdict["detail"],
        "calibration_rows": {
            "baseline": baseline["code"], "candidate": candidate["code"],
            "baseline_samples": sorted(baseline_refs), "candidate_samples": sorted(candidate_refs),
        },
    }
    return conn.execute(
        """
        INSERT INTO fit_comparisons(
            hull,baseline_version,candidate_version,acceptance_batch,acceptance_rows,readings_digest,
            baseline_fore_max_mm,baseline_aft_max_mm,candidate_fore_max_mm,candidate_aft_max_mm,
            fore_not_worse,aft_not_worse,one_end_improved,passed,detail,supersedes,created_by
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        (hull_code, baseline["code"], candidate["code"], batch, len(readings), digest,
         verdict["baseline_fore_max_mm"], verdict["baseline_aft_max_mm"],
         verdict["candidate_fore_max_mm"], verdict["candidate_aft_max_mm"],
         verdict["fore_not_worse"], verdict["aft_not_worse"], verdict["one_end_improved"],
         verdict["passed"], json.dumps(detail), supersedes, actor),
    ).fetchone()


def _held_out(conn, hull_code, candidate, batch, baseline=None):
    if candidate["hull"] != hull_code:
        raise DomainError(409, "Candidate fit belongs to a different hull")
    if candidate["status"] != CANDIDATE:
        raise DomainError(409, "Only a candidate fit can be compared")
    readings = batch_readings(conn, hull_code, batch)
    if not readings:
        raise DomainError(409, "Acceptance batch has no readings for this hull")
    fitting = {r["reference"] for r in samples_of(conn, candidate["id"])}
    if baseline is not None:
        fitting |= {r["reference"] for r in samples_of(conn, baseline["id"])}
    overlap = sorted({r["reference"] for r in readings} & fitting)
    if overlap:
        raise DomainError(
            409, "Acceptance readings must not have been used to fit either version: "
                 + ", ".join(overlap))
    return readings


def compare(conn, hull_code, candidate_code, batch, actor):
    """Evaluate a candidate against the live fit over one held-out batch."""
    candidate = get(conn, candidate_code)
    baseline = active_or_none(conn, hull_code)
    if baseline is None:
        raise DomainError(409, "Publish a baseline fit first")
    readings = _held_out(conn, hull_code, candidate, batch, baseline)
    verdict = evaluate(baseline, candidate, readings)
    return _store(conn, hull_code, baseline, candidate, batch, readings, verdict, actor)


def activate(conn, candidate_code, comparison_id, actor):
    """Recompute against the fit live right now, save that fresh conclusion, then swap.

    A stored comparison is evidence, never a standing licence: if readings were corrected or
    the fit in use has changed since the comparison was taken, the old verdict is voided and
    recomputed against the current baseline. A refused activation still returns the recomputed
    comparison so the caller can see exactly why it failed."""
    candidate = get(conn, candidate_code)
    if candidate["status"] != CANDIDATE:
        raise DomainError(409, "Only a candidate fit can be activated")
    stored = comparison(conn, comparison_id)
    if stored["candidate_version"] != candidate_code:
        raise DomainError(409, "Comparison does not belong to this candidate")
    if stored["voided_reason"] is not None:
        raise DomainError(409, "Comparison was voided; recompute the comparison first")
    current = active_or_none(conn, candidate["hull"])
    if current is None:
        raise DomainError(409, "No active fit version to compare against")

    batch = stored["acceptance_batch"]
    readings = _held_out(conn, candidate["hull"], candidate, batch, current)
    digest = readings_digest(readings)
    live = current["code"] == stored["baseline_version"]
    verdict = evaluate(current, candidate, readings)
    row = stored
    recomputed = not (live and digest == stored["readings_digest"])
    if recomputed:
        # Expired conclusion: void it and re-derive against the version in use right now.
        reason = ("acceptance readings corrected after comparison"
                  if digest != stored["readings_digest"]
                  else f"fit in use changed to {current['code']} before activation")
        conn.execute(
            "UPDATE fit_comparisons SET voided_reason=%s WHERE id=%s", (reason, stored["id"]),
        )
        row = _store(conn, candidate["hull"], current, candidate, batch,
                     readings, verdict, actor, supersedes=stored["id"])
        conn.execute(
            "UPDATE fit_comparisons SET superseded_by=%s WHERE id=%s", (row["id"], stored["id"]),
        )

    if not verdict["passed"]:
        raise ActivationRefused(
            f"Recomputed against {current['code']} as comparison {row['id']}, which "
            "did not pass the held-out acceptance gate",
            comparison_id=row["id"], passed=False, recomputed=recomputed)

    conn.execute(
        "UPDATE fit_versions SET status='retired', retired_at=now() WHERE id=%s", (current["id"],),
    )
    conn.execute(
        "UPDATE fit_versions SET status='active', activated_at=now() WHERE id=%s", (candidate["id"],),
    )
    return {"version": summary(get(conn, candidate_code)),
            "comparison_id": row["id"], "baseline_replaced": current["code"],
            "recomputed_at_activation": recomputed}
