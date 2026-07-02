"""Provenance Guard — Flask API.

Endpoints:
  POST /submit  — classify a text submission (rate-limited)
  POST /appeal  — contest a classification; status -> under_review
  GET  /log     — most recent structured audit entries
  GET  /health  — liveness check

Run: python app.py  (http://localhost:5000)
"""
from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

import config
import storage
from labels import label_for
from scoring import combine_signals
from signals.llm_signal import classify_with_llm
from signals.stylometry import analyze_stylometry

app = Flask(__name__)
storage.init_db()

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)


@app.errorhandler(429)
def rate_limited(e):
    return jsonify({
        "error": "rate_limited",
        "message": "Too many requests. Limit: " + str(e.description),
    }), 429


@app.get("/health")
def health():
    return jsonify({"status": "ok", "mock_llm": config.MOCK_LLM})


@app.post("/submit")
@limiter.limit(config.SUBMIT_RATE_LIMIT)
def submit():
    body = request.get_json(silent=True) or {}
    text = (body.get("text") or "").strip()
    creator_id = (body.get("creator_id") or "").strip()

    if not text or not creator_id:
        return jsonify({"error": "bad_request",
                        "message": "JSON body must include non-empty 'text' and 'creator_id'."}), 400
    if len(text) > 20000:
        return jsonify({"error": "bad_request",
                        "message": "Text too long (max 20,000 characters)."}), 400

    # Signal 1 — semantic (Groq LLM). May be None if the API is unavailable.
    llm = classify_with_llm(text)
    # Signal 2 — structural (stylometric heuristics). Always available.
    stylo = analyze_stylometry(text)

    combined = combine_signals(llm["score"] if llm else None, stylo["score"])
    label = label_for(combined["attribution"])

    result = {
        "attribution": combined["attribution"],
        "confidence": combined["confidence"],
        "llm_score": llm["score"] if llm else None,
        "llm_rationale": llm["rationale"] if llm else None,
        "stylo_score": stylo["score"],
        "stylo_metrics": stylo["metrics"],
        "notes": combined["notes"],
        "label": label,
    }
    content_id = storage.record_classification(creator_id, text, result)

    return jsonify({
        "content_id": content_id,
        "creator_id": creator_id,
        "attribution": combined["attribution"],
        "confidence": combined["confidence"],
        "signals": {
            "llm_score": result["llm_score"],
            "llm_rationale": result["llm_rationale"],
            "stylo_score": result["stylo_score"],
            "stylo_metrics": result["stylo_metrics"],
        },
        "scoring_notes": combined["notes"],
        "label": label,
        "status": "classified",
    })


@app.post("/appeal")
@limiter.limit(config.APPEAL_RATE_LIMIT)
def appeal():
    body = request.get_json(silent=True) or {}
    content_id = (body.get("content_id") or "").strip()
    reasoning = (body.get("creator_reasoning") or "").strip()

    if not content_id or not reasoning:
        return jsonify({"error": "bad_request",
                        "message": "JSON body must include 'content_id' and 'creator_reasoning'."}), 400

    try:
        updated = storage.file_appeal(content_id, reasoning)
    except KeyError:
        return jsonify({"error": "not_found",
                        "message": f"No content with id {content_id}."}), 404
    except ValueError:
        return jsonify({"error": "conflict",
                        "message": "This content is already under review."}), 409

    return jsonify({
        "content_id": content_id,
        "status": updated["status"],
        "original_attribution": updated["attribution"],
        "original_confidence": updated["confidence"],
        "message": "Appeal received. The classification is now under human review.",
    })


@app.get("/log")
def log():
    limit = request.args.get("limit", default=20, type=int)
    return jsonify({"entries": storage.get_log(min(max(limit, 1), 100))})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
