"""Generate a trim recommendation from trial evidence and compatible physical packs."""
from core.errors import DomainError
from core.jobs import enqueue
from domain import fit_versions
from domain.assets import compatible_packs, hull
from domain.draft_readings import for_trial
from domain.pair_selection import suggest
from domain.trial_book import draft_trial


def schedule(conn, code, actor):
    """Pin the fit in use right now so a queued job keeps that basis across later activations."""
    trial = draft_trial(conn, code)
    if for_trial(conn, code) is None:
        raise DomainError(409, "Record the unloaded hull's still-water draft before planning")
    # Serialize first-time baseline seeding on the hull row against concurrent activations.
    conn.execute("SELECT 1 FROM model_hulls WHERE code=%s FOR UPDATE", (trial["hull"],)).fetchone()
    fit = fit_versions.ensure_baseline(conn, trial["hull"], actor)
    return enqueue(conn, "estimate_ballast", {"trial": code, "fit_version": fit["code"]}, fit["code"])


def analyze(conn, code, fit_code):
    trial = draft_trial(conn, code)
    baseline = for_trial(conn, code)
    model = hull(conn, trial["hull"])
    fit = fit_versions.get(conn, fit_code)
    if fit["hull"] != model["code"]:
        raise DomainError(409, "Pinned fit belongs to a different hull")
    coefficients = fit_versions.coefficients(fit)
    current = fit_versions.active_or_none(conn, model["code"])
    return {
        "trial": code,
        "fit_version": fit["code"],
        "fit_response_mm_per_kg": fit_versions.summary(fit)["response_mm_per_kg"],
        "fit_still_active": current is not None and current["code"] == fit["code"],
        "active_fit_version": current["code"] if current else None,
        **suggest(model, coefficients, baseline, compatible_packs(conn, model, trial)),
    }
