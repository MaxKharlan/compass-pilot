"""Replay ordinary Compass requests against a private loopback server and temporary SQLite DB.

From a checkout, install site/requirements.txt in the current Python environment, then run:

    python validation/replay_workload.py --arrivals 246 --output forecast.json
    python validation/replay_workload.py --arrivals 1000 --output growth.json
    python validation/replay_workload.py --arrivals 4 --duration 8 --output smoke.json

The two presets use independent 3600-second windows. In the site image, pass --site-dir /app.
The model fixture responds in five seconds. Staff actions are scripted. All reported delays
refer to the application and its polling interval; they do not measure a human shift.
"""
import argparse
import asyncio
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import secrets
import socket
import sqlite3
from statistics import median
import sys
import tempfile
from threading import Thread
import time


LOOPBACK = "127.0.0.1"


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def distribution(values):
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "p50_ms": round(median(ordered), 2),
        "p95_ms": round(ordered[math.ceil(len(ordered) * 0.95) - 1], 2),
        "max_ms": round(ordered[-1], 2),
    }


def save(path, evidence):
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_suffix(".tmp")
        draft.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        draft.replace(path)


class ReviewFixture(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        time.sleep(5)
        result = b'{"status":"model_suggestion","urgency_level":2}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(result)))
        self.end_headers()
        try:
            self.wfile.write(result)
        except OSError:
            pass  # The final in-flight review can end after the run window.

    def log_message(self, *args):
        pass


@contextmanager
def local_site(site_dir, database, password):
    import uvicorn

    with ThreadingHTTPServer((LOOPBACK, 0), ReviewFixture) as fixture, socket.socket() as listener:
        fixture_thread = Thread(target=fixture.serve_forever, daemon=True)
        fixture_thread.start()
        listener.bind((LOOPBACK, 0))
        port = listener.getsockname()[1]
        os.environ.update(
            COMPASS_DB=str(database), COMPASS_PUBLIC_URL="", COMPASS_SMTP_HOST="",
            COMPASS_RAG_URL=f"http://{LOOPBACK}:{fixture.server_port}/triage",
            COMPASS_ALERT_SECONDS="480", COMPASS_TARGET_SECONDS="600", COMPASS_TRIAGE_TIMEOUT_SECONDS="60",
            NO_PROXY=LOOPBACK, no_proxy=LOOPBACK,
        )
        sys.path.insert(0, str(site_dir))
        import db
        from app import app

        db.initialize()
        db.save_staff("tester", "volunteer", password)
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("The isolated site did not start")
                time.sleep(0.02)
            yield port
        finally:
            server.should_exit = True
            thread.join(timeout=12)
            fixture.shutdown()
            fixture_thread.join()


class Browser:
    """A same-origin browser session with its own cookie jar and ordinary HTTP requests."""

    def __init__(self, port):
        self.port = port
        self.cookies = SimpleCookie()

    def request(self, method, path, payload):
        headers = {"Origin": f"http://{LOOPBACK}:{self.port}", "Sec-Fetch-Site": "same-origin"}
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{name}={value.value}" for name, value in self.cookies.items())
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        connection = HTTPConnection(LOOPBACK, self.port, timeout=12)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            for key, value in response.getheaders():
                if key.lower() == "set-cookie":
                    self.cookies.load(value)
            data = response.read()
            return response.status, json.loads(data)
        finally:
            connection.close()


def counts_in(database):
    with sqlite3.connect(database) as connection:
        reviews = dict(connection.execute("SELECT state, COUNT(*) FROM rag_reviews GROUP BY state"))
        messages, distinct = connection.execute(
            "SELECT COUNT(*), COUNT(DISTINCT request_id) FROM messages WHERE sender = 'guest'"
        ).fetchone()
        return {
            "tickets": connection.execute("SELECT COUNT(*) FROM tickets").fetchone()[0],
            "guest_messages": messages, "distinct_request_ids": distinct,
            "pending": reviews.get("pending", 0), "suggested": reviews.get("suggested", 0),
            "manual": reviews.get("manual", 0),
        }


async def replay(args, port, database, password):
    latencies = defaultdict(list)
    status_counts = defaultdict(Counter)
    errors = Counter()
    admitted = {}
    first_seen = {}
    sessions = set()
    actions = Counter()
    timeline = []
    staff = Browser(port)

    async def request(client, method, url, label, payload=None):
        started = time.monotonic()
        try:
            code, result = await asyncio.to_thread(client.request, method, url, payload)
            status_counts[label][code] += 1
            if code != 200:
                raise RuntimeError(f"HTTP {code}")
            return result
        except Exception as exc:
            errors[f"{label}/{type(exc).__name__}"] += 1
            raise
        finally:
            latencies[label].append(1000 * (time.monotonic() - started))

    await request(staff, "POST", "/api/staff/login", "staff_login", {"username": "tester", "password": password})
    start = time.monotonic()
    started_utc = utc()
    end = start + args.duration
    interval = args.duration / args.arrivals

    async def arrive(index):
        # Center each arrival within its interval so all submissions occur inside the window.
        await asyncio.sleep(max(0, start + (index + 0.5) * interval - time.monotonic()))
        actions["started"] += 1
        try:
            guest = Browser(port)
            initial = await request(guest, "GET", "/api/chat", "guest_open")
            if initial["ticket"] is not None:
                errors["nonempty_initial_chat"] += 1
            sessions.add(hashlib.sha256(guest.cookies["compass_guest"].value.encode()).digest())
            payload = {"body": "Учебная проверка очереди.", "request_id": f"arrival-{index:04d}"}
            submitted = time.monotonic()
            try:
                first = await request(guest, "POST", "/api/chat/message", "guest_message", payload)
            except OSError:
                actions["transport_retries"] += 1
                first = await request(guest, "POST", "/api/chat/message", "transport_retry", payload)
            ticket = first["ticket"]["id"]
            admitted[index] = (ticket, submitted, time.monotonic())

            if index % 25 == 0:
                actions["intentional_retries"] += 1
                repeated = await request(guest, "POST", "/api/chat/message", "intentional_retry", payload)
                if repeated["ticket"]["id"] != ticket or len(repeated["messages"]) != 1:
                    errors["non_idempotent_retry"] += 1
            if index % 20 == 0:
                await request(guest, "POST", "/api/chat/urgent", "guest_urgent")
            if index % 8 == 0:
                path = f"/api/staff/tickets/{ticket}"
                await request(staff, "POST", path + "/take", "staff_take")
                await request(staff, "POST", path + "/read", "staff_read")
                await request(staff, "POST", path + "/message", "staff_reply", {
                    "body": "Учебный ответ.", "request_id": "pilot-response",
                })
                seen = await request(guest, "GET", "/api/chat", "guest_poll_reply")
                if len(seen["messages"]) != 2 or seen["ticket"]["first_reply_at"] is None:
                    errors["reply_visibility"] += 1
                await request(staff, "POST", path + "/close", "staff_close")
                actions["synthetic_staff_replies"] += 1
        except Exception as exc:
            errors[f"arrival/{type(exc).__name__}"] += 1

    async def read_queue(label):
        queue = await request(staff, "GET", "/api/staff/queue", label)
        received = time.monotonic()
        for ticket in queue["tickets"]:
            first_seen.setdefault(ticket["id"], received)

    def checkpoint():
        state = {
            "utc": utc(), "elapsed_s": round(time.monotonic() - start, 2),
            "accepted": len(admitted), "visible": len(first_seen), "sessions": len(sessions),
            "counts": dict(actions), "database": counts_in(database), "errors": dict(errors),
        }
        timeline.append(state)
        if args.output:
            save(args.output.with_suffix(".progress.json"), state)

    async def poll():
        next_checkpoint = start
        while time.monotonic() < end:
            try:
                await read_queue("staff_poll")
            except (OSError, RuntimeError):
                pass  # Keep observing both errors and later successful polls.
            if time.monotonic() >= next_checkpoint:
                checkpoint()
                next_checkpoint += 30
            await asyncio.sleep(max(0, min(2.2, end - time.monotonic())))

    await asyncio.gather(poll(), *(arrive(index) for index in range(args.arrivals)))
    elapsed = time.monotonic() - start
    await read_queue("closing_poll")
    checkpoint()
    submitted_ms = []
    acknowledged_ms = []
    for ticket, submitted, acknowledged in admitted.values():
        if ticket in first_seen:
            submitted_ms.append(1000 * (first_seen[ticket] - submitted))
            acknowledged_ms.append(1000 * max(0, first_seen[ticket] - acknowledged))

    database_counts = counts_in(database)
    with sqlite3.connect(database) as connection:
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
        foreign_key_issues = len(connection.execute("PRAGMA foreign_key_check").fetchall())
    return {
        "started_utc": started_utc, "ended_utc": utc(), "window_seconds": args.duration,
        "measured_seconds": round(elapsed, 3), "expected": args.arrivals, "accepted": len(admitted),
        "distinct_sessions": len(sessions), "visible_to_staff": len(acknowledged_ms),
        "distinct_ticket_ids": len({record[0] for record in admitted.values()}),
        "missing_arrivals": args.arrivals - database_counts["distinct_request_ids"],
        "duplicate_guest_messages": database_counts["guest_messages"] - database_counts["distinct_request_ids"],
        "counts": dict(actions), "database": database_counts, "integrity": integrity,
        "foreign_key_issues": foreign_key_issues, "errors": dict(errors),
        "api_ms": {key: distribution(values) for key, values in latencies.items()},
        "submit_to_staff_visibility_ms": distribution(submitted_ms),
        "ack_to_staff_visibility_ms": distribution(acknowledged_ms),
        "statuses": {key: dict(values) for key, values in status_counts.items()},
        "model_fixture_seconds": 5, "poll_delay_seconds": 2.2, "timeline": timeline,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arrivals", type=int, default=246, help="Distinct guest sessions (forecast 246, growth 1000)")
    parser.add_argument("--duration", type=float, default=3600, help="Wall-clock seconds")
    parser.add_argument("--site-dir", type=Path, default=Path(__file__).resolve().parents[1] / "site")
    parser.add_argument("--output", type=Path, help="Aggregate JSON result and sibling .progress.json checkpoint")
    args = parser.parse_args()
    if args.arrivals < 1 or not math.isfinite(args.duration) or args.duration <= 0:
        parser.error("Use a positive finite duration and at least one arrival")
    if not (args.site_dir / "app.py").is_file() or not (args.site_dir / "db.py").is_file():
        parser.error("Point --site-dir at the Compass site application")
    with tempfile.TemporaryDirectory() as directory:
        database = Path(directory) / "replay.sqlite"
        password = secrets.token_urlsafe(24)
        with local_site(args.site_dir.resolve(), database, password) as port:
            result = asyncio.run(replay(args, port, database, password))
    save(args.output, result)
    if not args.output:
        print(json.dumps(result, indent=2))
    if result["errors"] or result["missing_arrivals"] or result["duplicate_guest_messages"] or (
        result["distinct_sessions"] != args.arrivals or result["visible_to_staff"] != args.arrivals
        or result["foreign_key_issues"] or result["integrity"] != "ok"
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
