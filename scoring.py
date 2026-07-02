"""Combine the two detection signals into one calibrated confidence score.

`confidence` reads as "confidence that this content is AI-generated" (0-1).
Rules (from planning.md §1-2):
  - combined = 0.6 * llm + 0.4 * stylo
  - if the signals disagree by > 0.4, clamp into the uncertain band [0.40, 0.60]
  - if the LLM signal is unavailable, use stylometry alone but clamp into the
    uncertain band — one signal never yields a high-confidence public verdict
  - thresholds are asymmetric: likely_ai needs >= 0.75, likely_human <= 0.35,
    because falsely accusing a human writer is the worst outcome
"""
import config


def _clamp(x: float, lo: float, hi: float) -> float:
    return min(max(x, lo), hi)


def combine_signals(llm_score: float | None, stylo_score: float) -> dict:
    """Return {"confidence": float, "attribution": str, "notes": [str]}."""
    notes = []

    if llm_score is None:
        lo, hi = config.UNCERTAIN_CLAMP
        confidence = _clamp(stylo_score, lo, hi)
        notes.append("llm signal unavailable; stylometry-only, clamped to uncertain band")
    else:
        confidence = config.LLM_WEIGHT * llm_score + config.STYLO_WEIGHT * stylo_score
        if abs(llm_score - stylo_score) > config.DISAGREEMENT_GAP:
            lo, hi = config.UNCERTAIN_CLAMP
            clamped = _clamp(confidence, lo, hi)
            if clamped != confidence:
                notes.append(f"signals disagree by {abs(llm_score - stylo_score):.2f} "
                             f"(> {config.DISAGREEMENT_GAP}); clamped to uncertain band")
            confidence = clamped

    confidence = round(confidence, 3)

    if confidence >= config.AI_THRESHOLD:
        attribution = "likely_ai"
    elif confidence <= config.HUMAN_THRESHOLD:
        attribution = "likely_human"
    else:
        attribution = "uncertain"

    return {"confidence": confidence, "attribution": attribution, "notes": notes}
