"""Local, staff-only review of new guest messages in Compass."""
import json
import os
from http.client import HTTPException
from urllib.request import Request, urlopen

from db import connect

TRIAGE_TIMEOUT_SECONDS = int(os.getenv("COMPASS_TRIAGE_TIMEOUT_SECONDS", "60"))
if TRIAGE_TIMEOUT_SECONDS < 1:
    raise ValueError("COMPASS_TRIAGE_TIMEOUT_SECONDS must be a positive integer")


def process_next_review():
    with connect() as conn:
        job = conn.execute(
            """SELECT r.message_id, m.body FROM rag_reviews r JOIN messages m ON m.id = r.message_id
               WHERE r.state = 'pending' ORDER BY r.message_id LIMIT 1"""
        ).fetchone()
    if job is None:
        return False

    url = os.getenv("COMPASS_RAG_URL", "http://127.0.0.1:8000/triage")
    level = None
    try:
        req = Request(url, data=json.dumps({"message": job["body"]}).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(req, timeout=TRIAGE_TIMEOUT_SECONDS + 10) as response:
            result = json.load(response)
        if isinstance(result, dict) and result.get("status") in ("urgent_rule", "model_suggestion"):
            candidate = result.get("urgency_level")
            if type(candidate) is int and 1 <= candidate <= 4:
                level = candidate
    except (OSError, HTTPException, ValueError):
        pass  # Keep the ticket visible for manual review.
    with connect(write=True) as conn:
        conn.execute(
            "UPDATE rag_reviews SET level = ?, state = ? WHERE message_id = ? AND state = 'pending'",
            (level, "suggested" if level is not None else "manual", job["message_id"]),
        )
    return True
