# Provenance Guard

A backend service any creative-sharing platform can plug into to classify submitted
text as AI-generated or human-written, score confidence in that classification,
surface a transparency label to readers, and handle appeals from creators who
believe they've been misclassified. 

---

## Setup

1. Clone the repo and create a virtual environment:

   ```bash
   python -m venv .venv
   source .venv/bin/activate   # Mac/Linux
   ```

2. Install dependencies: `pip install -r requirements.txt`
3. Copy `.env.example` to `.env` and add your Groq API key
4. Run the server: `python app.py` → http://localhost:5000

Optional: `MOCK_LLM=1 python app.py` runs offline with a simulated LLM signal
(dev/testing only — see AI Usage section for how this was used). I added this
after spending considerable time debugging Groq runtime issues, so the rest of the
project could still be tested end-to-end while keeping the real Groq path in
place.

---

## Architecture Overview

The full diagram lives in [`planning.md`](planning.md) under `## Architecture`.
The path a submission takes:

A client POSTs `{text, creator_id}` to `/submit`. Flask-Limiter checks the rate
limit first. The text then fans out to two independent detection signals — the
Groq LLM classifier (semantic) and pure-Python stylometric heuristics
(structural). Each returns an AI-likelihood in [0, 1]. `scoring.py` combines them
(`0.6·llm + 0.4·stylo`, with a disagreement clamp), the combined confidence picks
one of three transparency label variants, and the decision is written to SQLite —
a mutable `contents` row plus an append-only `audit_log` entry — before the JSON
response (content_id, attribution, confidence, both signal scores, label text)
returns to the client. An appeal POSTs a `content_id` to `/appeal`, which flips
that content's status to `under_review` and logs the creator's reasoning next to
a snapshot of the original decision.

| Endpoint | Purpose |
|---|---|
| `POST /submit` | Classify text; returns content_id, attribution, confidence, signals, label |
| `POST /appeal` | Contest a classification; status → `under_review` |
| `GET /log?limit=N` | Most recent structured audit entries |
| `GET /health` | Liveness check |

---

## Detection Signals

**Signal 1 — LLM classification (Groq `llama-3.3-70b-versatile`).** Asks the model
to holistically judge whether text reads as AI-generated, returning
`{ai_likelihood, rationale}` at temperature 0. It captures *semantic* patterns no
statistic can: even hedging, generic "balanced take" framing, absence of lived
specificity. **Why chosen:** it's the strongest single detector available on the
free tier and sees properties orthogonal to the second signal. **What it misses:**
it judges style, not provenance — a human writing in formal, hedged register
(academic, non-native speaker, corporate) looks "AI" to it, and lightly edited AI
output can fool it.

**Signal 2 — Stylometric heuristics (pure Python, `signals/stylometry.py`).**
Three statistics, each mapped to [0, 1] and averaged: **burstiness** (coefficient
of variation of sentence length — humans vary rhythm, LLMs are uniform),
**type-token ratio** (vocabulary diversity over the first 120 words; only applied
when text ≥ 80 words since TTR is mechanically inflated on short texts), and
**formal-marker rate** (LLM house-style boilerplate like "furthermore" and "it is
important to note" per 100 words). **Why chosen:** purely structural, deterministic,
free, and independent of the LLM's judgment — the two signals fail differently, so
their agreement is informative. **What it misses:** it can't read meaning. Poetry
with intentional repetition scores AI-like; texts under 40 words get a neutral 0.5
because the statistics are noise at that length.

---

## Confidence Scoring

`confidence` reads as *"confidence that this content is AI-generated"* (0–1).

- `combined = 0.6 × llm_score + 0.4 × stylo_score` — the LLM gets more weight as
  the richer signal.
- **Disagreement clamp:** if the signals differ by more than 0.4, the combined
  score is clamped into [0.40, 0.60]. When two independent detectors contradict
  each other, the honest answer is "uncertain," not a weighted average that looks
  confident.
- **LLM fallback:** if the Groq call fails, stylometry is used alone but clamped
  into the uncertain band — one signal never produces a high-confidence public
  verdict.
- **Asymmetric thresholds:** `likely_ai` requires ≥ 0.75; `likely_human` only
  ≤ 0.35; everything between is `uncertain`. Falsely labeling a human writer as AI
  is the worst outcome on a writing platform, so *accusing takes more evidence than
  clearing*. A 0.51 and a 0.95 land in different bands with different labels — there
  is no binary flip at 0.5.

**Validation.** I tested the four calibration inputs from the spec and checked
band placement and *ordering* (AI sample > edited-AI > formal-human > casual-human),
not just "does it run." Two example submissions with meaningfully different scores:

| Input | llm_score | stylo_score | confidence | attribution |
|---|---|---|---|---|
| High-confidence: "Artificial intelligence represents a transformative paradigm shift…" | 0.97 | 0.69 | **0.858** | `likely_ai` |
| Lower-confidence: "I've been thinking a lot about remote work lately…" (lightly edited AI) | 0.37 | 0.50 | **0.422** | `uncertain` |

The other two: casual ramen review → 0.018 `likely_human`; formal economics prose
→ 0.221 `likely_human` (correctly *not* flagged despite formal register — the
asymmetric threshold doing its job). An earlier calibration run exposed a bug:
TTR inflated on short texts dragged the clearly-AI sample into "uncertain," which
is why TTR now only applies at ≥ 80 words.

---

## Transparency Label

Exact text of all three variants (implemented verbatim in `labels.py`):

| Variant | Exact label text |
|---|---|
| High-confidence AI (`confidence ≥ 0.75`) | "⚠️ Likely AI-generated — Our checks found strong signs this piece was written by an AI tool rather than a person. Automated detection can be wrong, and the creator can appeal this label." |
| High-confidence human (`confidence ≤ 0.35`) | "✍️ Likely human-written — Our checks found strong signs this piece was written by a person. No detector is perfect, but nothing here suggests AI generation." |
| Uncertain (`0.35 < confidence < 0.75`) | "❓ Origin unclear — Our checks couldn't confidently tell whether this piece was written by a person or an AI tool. Please don't assume either way — automated detection is unreliable in this range." |

Design decisions: plain language, no scores or jargon; every variant admits
fallibility; only the AI variant mentions the appeal path, because that's the
variant that can wrongly harm a creator; the uncertain variant actively tells the
reader *not* to assume, rather than hedging vaguely.

---

## Appeals Workflow

`POST /appeal` with `{content_id, creator_reasoning}`:

1. Looks up the original decision (404 if unknown, 409 if already under review).
2. Updates the content's status to `under_review` in the `contents` table.
3. Appends an `appeal_filed` audit entry containing the creator's reasoning **and
   a snapshot of the original decision** (attribution, confidence, both signal
   scores, classification timestamp) — everything a human reviewer needs.
4. Returns a confirmation. No automated re-classification (per spec).

Verified response:

```json
{
  "content_id": "0aedaad6-4da4-4d62-8456-613a316ab697",
  "message": "Appeal received. The classification is now under human review.",
  "original_attribution": "likely_human",
  "original_confidence": 0.221,
  "status": "under_review"
}
```

---

## Rate Limiting

`POST /submit`: **10 per minute; 100 per day** (per client IP, Flask-Limiter,
in-memory storage). Reasoning: a real writer submits a finished piece — a few per
session at most; even a prolific poet posting all day stays far under 100/day. The
per-minute cap is what actually stops flooding scripts, while the daily cap bounds
sustained scripted abuse (and the Groq bill) without ever touching a legitimate
creator. `POST /appeal` is limited to **5 per minute; 20 per day** — appeals are
rarer than submissions and each one creates human review work, so the cap is
tighter.

Observed behavior — 12 rapid submissions (after 4 earlier submissions in the same
minute, so the 10/minute window was hit at request 6):

```
200 200 200 200 200 200 429 429 429 429 429 429
```

The 429 body: `{"error": "rate_limited", "message": "Too many requests. Limit: 10 per 1 minute"}`

---

## Audit Log

Every decision is appended to the `audit_log` table in SQLite
(`data/provenance.db`) and served by `GET /log`. Classification entries capture
timestamp, content_id, creator_id, attribution, combined confidence, both
individual signal scores (plus raw stylometric metrics and LLM rationale), the
label shown, and status. Appeal entries capture the reasoning plus a snapshot of
the original decision. Three real entries from `GET /log`:

```json
{
  "event_type": "classification",
  "timestamp": "2026-07-02T03:27:14.340Z",
  "content_id": "14aca039-ebc0-4cee-9ac0-fc248a9eeb30",
  "creator_id": "ai-writer",
  "attribution": "likely_ai",
  "confidence": 0.858,
  "llm_score": 0.97,
  "stylo_score": 0.69,
  "stylo_metrics": {
    "sentence_length_cv": 0.379, "burstiness_ai": 0.379,
    "type_token_ratio": null, "ttr_ai": "skipped (<80 words)",
    "formal_markers_per_100w": 18.605, "marker_ai": 1.0,
    "word_count": 43, "sentence_count": 3
  },
  "label": "⚠️ Likely AI-generated — Our checks found strong signs this piece was written by an AI tool rather than a person. Automated detection can be wrong, and the creator can appeal this label.",
  "status": "classified"
}
```

```json
{
  "event_type": "classification",
  "timestamp": "2026-07-02T03:27:14.346Z",
  "content_id": "0aedaad6-4da4-4d62-8456-613a316ab697",
  "creator_id": "econ-prof",
  "attribution": "likely_human",
  "confidence": 0.221,
  "llm_score": 0.15,
  "stylo_score": 0.327,
  "label": "✍️ Likely human-written — Our checks found strong signs this piece was written by a person. No detector is perfect, but nothing here suggests AI generation.",
  "status": "classified"
}
```

```json
{
  "event_type": "appeal_filed",
  "timestamp": "2026-07-02T03:27:14.369Z",
  "content_id": "0aedaad6-4da4-4d62-8456-613a316ab697",
  "creator_id": "econ-prof",
  "appeal_reasoning": "I wrote this myself from personal experience. I am a non-native English speaker and my writing style may appear more formal than typical.",
  "status": "under_review",
  "original_decision": {
    "attribution": "likely_human", "confidence": 0.221,
    "llm_score": 0.15, "stylo_score": 0.327,
    "classified_at": "2026-07-02T03:27:14.346Z"
  }
}
```

---

## Known Limitations

**Formal prose by non-native English speakers is the system's most likely false
positive.** A learned academic register — uniform sentence lengths, hedged claims,
connectives like "furthermore" — trips the burstiness metric, the formal-marker
metric, *and* the LLM's style judgment simultaneously, because all three treat
"regular and formal" as evidence of machine generation. This is a property of the
signals, not a data problem: both signals measure style, and style is only a proxy
for provenance. The asymmetric 0.75 threshold and the appeal path are mitigations,
not fixes. Related: poetry with intentional repetition and short regular lines
reads as machine uniformity to the stylometric signal, and any text under 40 words
gets a neutral stylometric score, so short submissions cluster in "uncertain."

If deploying for real I'd add: per-creator (not per-IP) rate limits behind auth, a
reviewer queue UI for appeals, persistent rate-limit storage (Redis), and
calibration against a labeled corpus instead of four hand-picked samples.

---

## Spec Reflection

**How the spec helped:** writing the three label variants and the exact thresholds
in `planning.md` before coding meant `labels.py` and `scoring.py` were nearly
transcription — and it gave me something concrete to verify AI-generated code
against (I caught the generated scoring logic drifting toward symmetric 0.5
cutoffs precisely because the spec said 0.75/0.35).

**Where implementation diverged:** the spec described the type-token ratio as
always applied over the first 120 words. Calibration testing showed TTR is
mechanically inflated on short texts — the clearly-AI sample scored `uncertain`
because its 43 words produced a TTR of 0.88, dragging the stylometric score down.
I changed the implementation (and then the spec) to skip TTR under 80 words and
average only the remaining metrics. The lesson: the combining rule survived
contact with real inputs, but individual metric assumptions didn't.

---

## AI Usage

1. Used claude to research best practices, brainstorm, and iterate together to come up with workable plan. For eg: use lab as structure to organize files and partitions responsibility.
2. **Generated the Flask app skeleton and both signal functions** from the
   `planning.md` detection-signals section and architecture diagram (per the AI
   Tool Plan). What I revised: the first version of the stylometry function
   applied TTR to all texts; my 4-input calibration test showed the clearly-AI
   sample landing in "uncertain" because of short-text TTR inflation, so I
   overrode it to skip TTR under 80 words and verified all four samples then
   landed in their intended bands (0.858 / 0.018 / 0.221 / 0.422).
3. **Added a temporary `MOCK_LLM` fallback** after I had issues getting the Groq
   call to run reliably and spent considerable time debugging that path. The mock
   lets the required production layer (rate limiting, appeals, audit logging, and
   label selection) run locally for now, while the real Groq-based signal remains
   implemented and is still the default when `MOCK_LLM` is not enabled.

---

## Repository Structure

```
ai201-project4-provenance-guard/
├── app.py                  ← Flask routes: /submit, /appeal, /log, /health
├── scoring.py              ← signal combination, disagreement clamp, thresholds
├── labels.py               ← the three transparency label variants (verbatim)
├── storage.py              ← SQLite: contents table + append-only audit_log
├── config.py               ← thresholds, weights, rate limits, model name
├── signals/
│   ├── llm_signal.py       ← Signal 1: Groq LLM classifier (+ offline mock)
│   └── stylometry.py       ← Signal 2: burstiness, TTR, formal-marker rate
├── planning.md             ← spec written before implementation (+ architecture)
├── requirements.txt
└── .env.example            ← GROQ_API_KEY goes in .env (gitignored)
```

## Quick Test

```bash
# Submit
curl -s -X POST http://localhost:5000/submit \
  -H "Content-Type: application/json" \
  -d '{"text": "The sun dipped below the horizon, painting the sky in hues of amber and rose. I sat on the porch, coffee in hand, watching the neighborhood slowly go quiet.", "creator_id": "test-user-1"}' | python -m json.tool

# Appeal (paste content_id from the submit response)
curl -s -X POST http://localhost:5000/appeal \
  -H "Content-Type: application/json" \
  -d '{"content_id": "PASTE-CONTENT-ID-HERE", "creator_reasoning": "I wrote this myself."}' | python -m json.tool

# Audit log
curl -s http://localhost:5000/log | python -m json.tool
```
