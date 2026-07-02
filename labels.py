"""Transparency labels shown to readers on the platform.

Three variants keyed by attribution. Design rules (planning.md §3): plain
language, no scores or jargon, every variant admits fallibility, and the AI
variant explicitly mentions the appeal path (false-positive asymmetry).
"""

LABELS = {
    "likely_ai": (
        "⚠️ Likely AI-generated — Our checks found strong signs this piece was "
        "written by an AI tool rather than a person. Automated detection can be "
        "wrong, and the creator can appeal this label."
    ),
    "likely_human": (
        "✍️ Likely human-written — Our checks found strong signs this piece was "
        "written by a person. No detector is perfect, but nothing here suggests "
        "AI generation."
    ),
    "uncertain": (
        "❓ Origin unclear — Our checks couldn't confidently tell whether this "
        "piece was written by a person or an AI tool. Please don't assume either "
        "way — automated detection is unreliable in this range."
    ),
}


def label_for(attribution: str) -> str:
    return LABELS[attribution]
