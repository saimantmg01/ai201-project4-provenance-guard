# Planning — Provenance Guard

**AI201 Project 4 — written before implementation.**

Provenance Guard is a backend service a creative-sharing platform can plug into to
classify submitted text as AI-generated or human-written, score its own confidence,
surface a transparency label, and handle creator appeals.

---

## 1. Detection Signals

Two distinct signals — one semantic, one structural.

### Signal 1 — LLM classification (Groq, `llama-3.3-70b-versatile`)

- **What it measures:** holistic semantic/stylistic coherence — does the text *read*
  like model output (even hedging, generic framing, "balanced take" structure,
  absence of lived specificity)?
- **Why it differs between human and AI writing:** LLM output has recognizable
  discourse patterns (intro–caveat–conclusion scaffolding, hedged claims, low
  personal specificity) that another LLM is good at spotting holistically.
- **Output shape:** JSON from the model → parsed to a float `llm_score ∈ [0, 1]`,
  where 1.0 = confidently AI-generated, plus a short `rationale` string.
- **Blind spot:** it judges *style*, not provenance. A human who writes in a formal,
  hedged register (academic, non-native speaker, corporate) looks "AI" to it. Also
  non-deterministic and can be fooled by lightly edited AI output.

### Signal 2 — Stylometric heuristics (pure Python)

Three measurable statistics, each mapped to [0, 1] AI-likelihood then averaged:

| Metric | What it captures | Direction |
|---|---|---|
| Burstiness (coefficient of variation of sentence length) | Humans vary sentence length a lot; LLMs are uniform | low CV → AI-like |
| Type-token ratio (vocabulary diversity, first 120 words; only applied when text ≥ 80 words since TTR is inflated on short texts) | LLMs reuse safe vocabulary; humans are messier/more diverse | low TTR → AI-like |
| Formal-marker rate ("furthermore", "it is important to note", "stakeholders", …) per 100 words | LLM house style leans on connective/hedging boilerplate | high rate → AI-like |

- **Output shape:** float `stylo_score ∈ [0, 1]` (1.0 = AI-like), plus the raw
  metrics for the audit log.
- **Blind spot:** purely structural — it can't read meaning. Formal *human* writing
  (academic prose) scores AI-like; a poem with deliberate repetition and simple
  vocabulary scores AI-like. Unreliable under ~40 words (returns neutral 0.5).

**Why this pairing:** one signal is semantic, one is structural. They fail in
different ways, so agreement between them is informative and disagreement is a
signal in itself (see combining rule below).

### Combining rule

```
combined = 0.6 * llm_score + 0.4 * stylo_score
```

LLM gets more weight (richer signal). **Disagreement guard:** if
`|llm_score − stylo_score| > 0.4`, clamp `combined` into [0.40, 0.60] — when the
signals contradict each other we refuse to be confident.

If the LLM signal is unavailable (API error / offline), `llm_score` is `null`, the
stylometric score is used alone, and the result is clamped into the uncertain band
— we never issue a high-confidence verdict from one signal.

---

## 2. Uncertainty Representation

`confidence` is the combined score above, read as **"confidence that this content is
AI-generated"** (matching the spec's sample log entry: `"attribution": "likely_ai",
"confidence": 0.78`). So 0.6 means "leaning AI, but not enough to say so publicly."

**Thresholds (deliberately asymmetric):**

| Combined score | Attribution |
|---|---|
| ≥ 0.75 | `likely_ai` |
| ≤ 0.35 | `likely_human` |
| 0.35 – 0.75 | `uncertain` |

The AI band starts at 0.75 but the human band already starts at 0.35: falsely
labeling a human writer as AI is the worst outcome on a writing platform, so
accusing takes much more evidence than clearing. A 0.51 and a 0.95 land in
different bands and produce different labels — there is no binary flip at 0.5.

**Calibration check:** test with 4+ inputs (clearly AI, clearly human, formal human,
edited AI) and verify the scores order correctly and land in the intended bands.
Scores are design targets, not probabilities — we validate *ordering and band
placement*, not statistical calibration.

---

## 3. Transparency Label Design

Exact text per variant (also implemented verbatim in `labels.py`):

- **High-confidence AI** (`likely_ai`):
  > "⚠️ Likely AI-generated — Our checks found strong signs this piece was written by an AI tool rather than a person. Automated detection can be wrong, and the creator can appeal this label."
- **High-confidence human** (`likely_human`):
  > "✍️ Likely human-written — Our checks found strong signs this piece was written by a person. No detector is perfect, but nothing here suggests AI generation."
- **Uncertain**:
  > "❓ Origin unclear — Our checks couldn't confidently tell whether this piece was written by a person or an AI tool. Please don't assume either way — automated detection is unreliable in this range."

Design rules: plain language, no numbers/jargon, every variant admits fallibility,
and the AI variant explicitly mentions the appeal path (false-positive asymmetry).

---

## 4. Appeals Workflow

- **Who:** the creator of a classified submission (identified by `content_id`;
  a real platform would authenticate `creator_id` — out of scope here).
- **They provide:** `content_id` + `creator_reasoning` (required, free text).
- **On receipt the system:**
  1. Looks up the original decision (404 if unknown id, 409 if already under review).
  2. Sets the content's `status` → `under_review` in SQLite.
  3. Writes an `appeal_filed` audit entry containing the reasoning **and a snapshot
     of the original decision** (attribution, confidence, both signal scores).
  4. Returns a confirmation with the new status.
- **A human reviewer would see:** the submitted text, both signal scores and the
  combined confidence, the label that was shown, the creator's reasoning, and
  timestamps — everything needed to overturn or uphold. No automated
  re-classification (per spec).

---

## 5. Anticipated Edge Cases

1. **Poetry with deliberate repetition and simple vocabulary** — repetition tanks
   type-token ratio and short regular lines flatten sentence-length variance, so
   the stylometric signal reads intentional craft as machine uniformity.
2. **Formal writing by non-native English speakers** — learned academic register
   ("furthermore", uniform sentences, hedged claims) trips both the formal-marker
   metric and the LLM's style judgment. This is the classic false positive; the
   asymmetric thresholds and appeal path exist for exactly this case.
3. **Very short submissions (< 40 words)** — too little text for stable statistics;
   stylometry returns neutral 0.5 so short texts gravitate to "uncertain" rather
   than getting a confident verdict from noise.

---

## Architecture

```
SUBMISSION FLOW
                          raw text + creator_id
  client ──POST /submit──────────────────────────► Flask app
                                                     │  (Flask-Limiter: 10/min, 100/day)
                    ┌────────────────────────────────┤
                    ▼ raw text                       ▼ raw text
        Signal 1: Groq LLM classifier      Signal 2: stylometric heuristics
        (llm_score 0–1 + rationale)        (stylo_score 0–1 + raw metrics)
                    │                                │
                    └───────► confidence scoring ◄───┘
                              combined = 0.6·llm + 0.4·stylo
                              (+ disagreement clamp)
                                       │ combined score
                                       ▼
                              label generator
                              (≥0.75 AI / ≤0.35 human / else uncertain)
                                       │ attribution + label text
                        ┌──────────────┴──────────────┐
                        ▼                             ▼
              SQLite: contents row          SQLite: audit_log entry
              (status = "classified")       (scores, signals, label)
                        │
                        ▼
              JSON response ──► client
              {content_id, attribution, confidence, signals, label}

APPEAL FLOW
  client ──POST /appeal {content_id, creator_reasoning}──► Flask app
              │ look up original decision (contents table)
              ▼
     status → "under_review"  ──►  audit_log: appeal_filed entry
              │                    (reasoning + original decision snapshot)
              ▼
     JSON confirmation ──► client

  GET /log ──► latest audit entries (JSON)      GET /health ──► liveness
```

**Narrative:** a submission hits `/submit` (rate-limited), fans out to the two
independent signals, their scores are combined into one confidence score, the score
picks one of three label variants, and the decision is persisted to the `contents`
table and appended to the audit log before the response returns. An appeal
references a prior `content_id`, flips its status to `under_review`, and logs the
creator's reasoning next to a snapshot of the original decision.

---

## API Surface

| Endpoint | In | Out |
|---|---|---|
| `POST /submit` | `{text, creator_id}` | `{content_id, attribution, confidence, signals:{llm_score, llm_rationale, stylo_score, stylo_metrics}, label, status}` |
| `POST /appeal` | `{content_id, creator_reasoning}` | `{content_id, status: "under_review", message}` |
| `GET /log?limit=N` | — | `{entries: [...]}` most recent audit entries |
| `GET /health` | — | `{status: "ok"}` |

---

## AI Tool Plan

| Milestone | Context to give AI | Ask for | Verify |
|---|---|---|---|
| M3 — submit + first signal | Detection Signals §1, architecture diagram, API surface | Flask skeleton, `POST /submit`, Groq signal returning `{score, rationale}` | Call the signal directly on sample inputs; confirm route response matches the API table |
| M4 — second signal + scoring | Detection Signals §1, Uncertainty §2, architecture diagram | Stylometry function and combining/threshold logic | Run 4 calibration inputs; confirm ordering, score bands, and exact 0.75/0.35 thresholds |
| M5 — production layer | Label §3, Appeals §4, architecture diagram | Label mapping, `POST /appeal`, Flask-Limiter, `GET /log` | Confirm all 3 labels are reachable, appeals set `under_review`, logs include appeals, and rate limits return 429 |
