"""Signal 2 — stylometric heuristics (pure Python, no external libraries).

The *structural* signal: measurable statistics that differ between human and AI
writing, independent of meaning. Three metrics, each mapped to an AI-likelihood
in [0, 1], then averaged:

1. Burstiness — coefficient of variation of sentence length. Humans mix short
   and long sentences; LLM output is rhythmically uniform. Low CV -> AI-like.
2. Type-token ratio — vocabulary diversity over the first 120 words. LLMs reuse
   safe vocabulary; humans are messier. Low TTR -> AI-like. Only applied when
   the text has >= 80 words (TTR is inflated on short texts).
3. Formal-marker rate — LLM house-style boilerplate ("furthermore",
   "it is important to note", ...) per 100 words. High rate -> AI-like.

Blind spots: poetry with intentional repetition, formal human prose, and any
text under ~40 words (too little data — returns neutral 0.5).
"""
import re
import statistics

FORMAL_MARKERS = [
    "furthermore", "moreover", "additionally", "in conclusion",
    "it is important to note", "it is essential", "it is crucial",
    "plays a crucial role", "plays a vital role", "in today's world",
    "stakeholders", "paradigm", "transformative", "delve",
    "a testament to", "in the realm of", "landscape of",
    "it is equally", "various sectors", "responsible deployment",
    "on the other hand", "studies show",
]

MIN_WORDS = 40


def _clamp01(x: float) -> float:
    return min(max(x, 0.0), 1.0)


def _sentences(text: str) -> list[str]:
    parts = re.split(r"[.!?]+", text)
    return [p.strip() for p in parts if p.strip()]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z']+", text.lower())


def analyze_stylometry(text: str) -> dict:
    """Return {"score": float, "metrics": {...}} — score in [0,1], 1.0 = AI-like."""
    words = _words(text)
    sents = _sentences(text)

    if len(words) < MIN_WORDS or len(sents) < 2:
        return {
            "score": 0.5,
            "metrics": {"note": f"text too short for stable stylometry "
                                f"(<{MIN_WORDS} words or <2 sentences); neutral 0.5"},
        }

    # 1) Burstiness: coefficient of variation of sentence lengths (in words).
    lengths = [len(_words(s)) for s in sents]
    mean_len = statistics.mean(lengths)
    cv = (statistics.pstdev(lengths) / mean_len) if mean_len else 0.0
    # Human casual writing: CV ~0.55+. LLM output: CV ~0.15-0.35.
    burstiness_ai = _clamp01((0.55 - cv) / 0.45)

    # 2) Type-token ratio on the first 120 words (window limits length bias).
    #    Skipped under 80 words — TTR is mechanically inflated on short texts.
    ttr = None
    ttr_ai = None
    if len(words) >= 80:
        window = words[:120]
        ttr = len(set(window)) / len(window)
        # Humans ~0.72+, LLMs ~0.5-0.62 in this window.
        ttr_ai = _clamp01((0.74 - ttr) / 0.30)

    # 3) Formal-marker rate per 100 words.
    lowered = text.lower()
    hits = sum(lowered.count(m) for m in FORMAL_MARKERS)
    rate = hits / len(words) * 100
    # ~1.5 markers per 100 words is saturated LLM house style.
    marker_ai = _clamp01(rate / 1.5)

    components = [burstiness_ai, marker_ai] + ([ttr_ai] if ttr_ai is not None else [])
    score = sum(components) / len(components)
    return {
        "score": round(score, 3),
        "metrics": {
            "sentence_length_cv": round(cv, 3),
            "burstiness_ai": round(burstiness_ai, 3),
            "type_token_ratio": round(ttr, 3) if ttr is not None else None,
            "ttr_ai": round(ttr_ai, 3) if ttr_ai is not None else "skipped (<80 words)",
            "formal_markers_per_100w": round(rate, 3),
            "marker_ai": round(marker_ai, 3),
            "word_count": len(words),
            "sentence_count": len(sents),
        },
    }
