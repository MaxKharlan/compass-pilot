"""Compare shadow decisions offline using existing Compass MVP message IDs."""
import argparse
from contextlib import closing
from http.client import HTTPException
import json
import os
from pathlib import Path
import sqlite3
import sys
from time import perf_counter, sleep, time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


OPENER = build_opener(ProxyHandler({}))
RESULT_STATUSES = {
    "ok", "insufficient_context", "model_timeout", "model_unavailable", "invalid_response",
}
SUCCESS_STATUSES = {"ok", "insufficient_context"}
RETRY_DELAYS = (1, 3)
BUSY_DELAY = 1
PAUSE_STATUSES = {"disabled", "misconfigured"}
TEMPORARY_STATUSES = {
    "model_timeout", "model_unavailable", "shadow_api_timeout", "shadow_api_unavailable",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS shadow_source (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    source_identity TEXT NOT NULL,
    first_message_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS shadow_reviews (
    message_id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL,
    model TEXT,
    prompt_version TEXT,
    status TEXT NOT NULL,
    urgency_level INTEGER CHECK (urgency_level BETWEEN 1 AND 4),
    duration_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS shadow_jobs (
    message_id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL,
    attempt_count INTEGER NOT NULL,
    last_error TEXT,
    next_retry_at REAL
);
"""


def source_uri(path):
    return path.as_uri() + "?mode=ro"


def source_identity(path):
    stat = path.stat()
    return json.dumps([path.as_uri(), stat.st_dev, stat.st_ino])


def open_results(path, source):
    if path == source or (path.exists() and path.samefile(source)):
        raise ValueError("Use a different file for shadow results")
    fd = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(fd)
    return sqlite3.connect(path, uri=True, timeout=2)


def initialize(source, output):
    identity = source_identity(source)
    with closing(sqlite3.connect(source_uri(source), uri=True, timeout=1)) as live:
        watermark = live.execute("SELECT coalesce(max(message_id), 0) FROM rag_reviews").fetchone()[0]
    with output:
        output.executescript(SCHEMA)
        output.execute(
            "INSERT OR IGNORE INTO shadow_source VALUES (1, ?, ?)",
            (identity, watermark),
        )
        ensure_source_identity(source, output)


def ensure_source_identity(source, output):
    expected = output.execute("SELECT source_identity FROM shadow_source WHERE id = 1").fetchone()[0]
    if expected != source_identity(source):
        raise ValueError("This results file belongs to another Compass database")


def next_review(source, output):
    ensure_source_identity(source, output)
    boundary = output.execute(
        "SELECT first_message_id FROM shadow_source WHERE id = 1"
    ).fetchone()[0]
    output.execute("ATTACH DATABASE ? AS live", (source_uri(source),))
    try:
        with closing(output.execute(
            """WITH paused AS (
                   SELECT j.message_id
                   FROM main.shadow_jobs j
                   JOIN live.rag_reviews r ON r.message_id = j.message_id
                   LEFT JOIN main.shadow_reviews done ON done.message_id = j.message_id
                   WHERE j.last_error IN ('disabled', 'misconfigured')
                     AND done.message_id IS NULL
                   ORDER BY j.message_id LIMIT 1
               )
               SELECT r.message_id, r.ticket_id, m.body, coalesce(j.attempt_count, 0)
               FROM live.rag_reviews r
               JOIN live.messages m ON m.id = r.message_id AND m.ticket_id = r.ticket_id
               LEFT JOIN main.shadow_jobs j ON j.message_id = r.message_id
               LEFT JOIN main.shadow_reviews done ON done.message_id = r.message_id
               WHERE r.message_id > ? AND m.sender = 'guest' AND done.message_id IS NULL
                 AND (j.next_retry_at IS NULL OR j.next_retry_at <= ?)
                 AND r.message_id = coalesce((SELECT message_id FROM paused), r.message_id)
               ORDER BY r.message_id LIMIT 1""",
            (boundary, time()),
        )) as pending:
            return pending.fetchone()
    finally:
        output.execute("DETACH DATABASE live")


def request_review(url, text):
    request = Request(
        url, data=json.dumps({"message": text}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with OPENER.open(request, timeout=130) as response:
            result = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            return None, None, "disabled", None
        if 500 <= error.code < 600:
            return None, None, f"shadow_http_{error.code}", None
        return None, None, "shadow_http_error", None
    except TimeoutError:
        return None, None, "shadow_api_timeout", None
    except URLError as error:
        status = "shadow_api_timeout" if isinstance(error.reason, TimeoutError) else "shadow_api_unavailable"
        return None, None, status, None
    except (OSError, HTTPException):
        return None, None, "shadow_api_unavailable", None
    except (ValueError, TypeError):
        return None, None, "invalid_shadow_response", None

    if not isinstance(result, dict):
        return None, None, "invalid_shadow_response", None
    model = result.get("model")
    prompt = result.get("prompt_version")
    status = result.get("status")
    level = result.get("urgency_level")
    if not isinstance(model, str) or not isinstance(prompt, str) or not isinstance(status, str):
        return None, None, "invalid_shadow_response", None
    if status in {"model_busy", "misconfigured"}:
        return model, prompt, status, None
    if status in RESULT_STATUSES and (
        (status == "ok" and type(level) is int and 1 <= level <= 4)
        or (status != "ok" and level is None and "urgency_level" in result)
    ):
        return model, prompt, status, level
    return None, None, "invalid_shadow_response", None


def process_next(source, output, url):
    job = next_review(source, output)
    if job is None:
        return "idle"
    message_id, ticket_id, body, attempts = job
    started = perf_counter()
    model, prompt, status, level = request_review(url, body)
    duration_ms = round((perf_counter() - started) * 1000)
    error = None if status in SUCCESS_STATUSES else status
    next_retry = None
    outcome = "recorded"
    if status in PAUSE_STATUSES:
        outcome = status
    elif status == "model_busy":
        outcome = "scheduled"
        next_retry = time() + BUSY_DELAY
    else:
        attempts += 1
        if status in TEMPORARY_STATUSES or status.startswith("shadow_http_5"):
            if attempts <= len(RETRY_DELAYS):
                outcome = "scheduled"
                next_retry = time() + RETRY_DELAYS[attempts - 1]
            else:
                status = "retry_exhausted"
    ensure_source_identity(source, output)
    with output:
        job_update = output.execute(
            """INSERT INTO shadow_jobs (message_id, ticket_id, attempt_count, last_error, next_retry_at)
               SELECT ?, ?, ?, ?, ?
               WHERE NOT EXISTS (SELECT 1 FROM shadow_reviews WHERE message_id = ?)
               ON CONFLICT (message_id) DO UPDATE SET
                   attempt_count = excluded.attempt_count,
                   last_error = coalesce(excluded.last_error, shadow_jobs.last_error),
                   next_retry_at = excluded.next_retry_at""",
            (message_id, ticket_id, attempts, error, next_retry, message_id),
        )
        if job_update.rowcount and outcome == "recorded":
            output.execute(
                """INSERT INTO shadow_reviews
                   (message_id, ticket_id, model, prompt_version, status, urgency_level, duration_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (message_id, ticket_id, model, prompt, status, level, duration_ms),
            )
    return outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mvp-db", required=True, type=Path)
    parser.add_argument("--results-db", required=True, type=Path)
    parser.add_argument("--url", default="http://127.0.0.1:8000/v1/shadow/triage")
    args = parser.parse_args()
    try:
        source = args.mvp_db.resolve(strict=True)
        with closing(open_results(args.results_db.resolve(), source)) as output:
            initialize(source, output)
            print("Shadow observer ready; waiting for new guest messages.", flush=True)
            last_status = None
            while True:
                try:
                    status = process_next(source, output, args.url)
                except sqlite3.OperationalError as error:
                    if (error.sqlite_errorcode & 0xff) not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                        raise
                    status = "database_busy"
                if status != last_status and (status in PAUSE_STATUSES or status == "database_busy"):
                    print(f"Shadow observer paused: {status}", file=sys.stderr, flush=True)
                last_status = status
                if status not in {"recorded", "scheduled"}:
                    sleep(0.25 if status == "idle" else 1)
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(2, f"Shadow observer could not continue: {error}\n")


if __name__ == "__main__":
    main()
