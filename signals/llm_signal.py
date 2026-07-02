"""Signal 1 — LLM-based classification via Groq.

Asks llama-3.3-70b-versatile to holistically assess whether text reads as
AI-generated, returning a score in [0, 1] (1.0 = confidently AI) plus a short
rationale. This is the *semantic* signal: it judges discourse patterns, hedging,
and specificity that structural statistics can't see.

Blind spot: it judges style, not provenance — formal human writing looks "AI" to
it. That is why it is never used alone (see scoring.py).
"""
import json
import re

import config

PROMPT = """You are an AI-content detector for a creative writing platform.
Assess whether the following text was written by an AI language model or a human.

Consider: even hedging, generic "balanced" framing, boilerplate connectives
(furthermore / it is important to note), uniform sentence rhythm, and absence of
lived, concrete specificity — versus human markers like irregularity, strong
opinions, typos, and idiosyncratic detail.

Respond with ONLY a JSON object, no other text:
{"ai_likelihood": <float 0.0-1.0, where 1.0 = certainly AI-generated>, "rationale": "<one sentence>"}

TEXT:
---
%s
---"""


def _mock_score(text: str) -> dict:
    """Deterministic offline stand-in for the Groq call (MOCK_LLM=1).

    Dev/testing only — a crude keyword heuristic so the full pipeline can be
    exercised without network access. Never use in real classification.
    """
    lowered = text.lower()
    markers = ["furthermore", "it is important to note", "stakeholders",
               "paradigm", "moreover", "in conclusion", "transformative",
               "studies show", "it is equally essential", "various sectors"]
    hits = sum(1 for m in markers if m in lowered)
    words = max(len(text.split()), 1)
    informal = sum(1 for m in ["honestly", "lol", "ok so", "i was", "my friend",
                               "won't", "didn't", "way too"] if m in lowered)
    score = min(0.15 + 0.22 * hits - 0.12 * informal + (0.1 if words > 60 else 0.0), 0.97)
    return {"score": round(max(score, 0.03), 2),
            "rationale": f"[MOCK] {hits} formal marker(s), {informal} informal marker(s)."}


def classify_with_llm(text: str) -> dict | None:
    """Return {"score": float, "rationale": str}, or None if the signal failed.

    Callers must treat None as 'signal unavailable' — scoring.py then falls back
    to stylometry alone and clamps the result into the uncertain band.
    """
    if config.MOCK_LLM:
        return _mock_score(text)

    try:
        from groq import Groq

        client = Groq(api_key=config.GROQ_API_KEY)
        resp = client.chat.completions.create(
            model=config.GROQ_MODEL,
            messages=[{"role": "user", "content": PROMPT % text}],
            temperature=0.0,
            max_tokens=200,
        )
        raw = resp.choices[0].message.content.strip()
        # Be defensive: pull the first JSON object out of the reply.
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if not match:
            return None
        data = json.loads(match.group(0))
        score = float(data["ai_likelihood"])
        score = min(max(score, 0.0), 1.0)
        return {"score": round(score, 3),
                "rationale": str(data.get("rationale", ""))[:300]}
    except Exception as exc:  # network error, bad JSON, rate limit, etc.
        print(f"[llm_signal] unavailable: {exc}")
        return None
