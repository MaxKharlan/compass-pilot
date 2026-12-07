"""Check the periods, urgency history and human response times in coordinator reports."""
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from test_site import db, site


class CoordinatorReports(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"COMPASS_DB": str(Path(directory) / "reports.sqlite3")}))
        db.initialize()
        site.rate_limits.clear()
        self.now = int(time.time())
        self.enterContext(patch.object(site.time, "time", return_value=self.now))
        self.browser = TestClient(site.app)
        self.addCleanup(self.browser.close)

    def login(self, role):
        db.save_staff(role, role, "test-password")
        self.browser.post("/api/staff/login", json={"username": role, "password": "test-password"}).raise_for_status()

    def report(self, start, end):
        return self.browser.get("/api/coordinator/report", params={"start": start, "end": end})

    def test_role_period_validation_and_empty_report(self):
        start, end = self.now - 3600, self.now + 3600
        self.assertEqual(self.report(start, end).status_code, 401)
        self.login("volunteer")
        self.assertEqual(self.report(start, end).status_code, 403)
        self.login("coordinator")
        self.assertEqual(self.report(start, end).json(), {
            "start": start, "end": end, "as_of": self.now,
            "total": 0, "urgent": 0, "read_within_10m": 0, "reply_within_10m": 0,
            "read_over_1h": 0, "reply_over_1h": 0, "unread": 0, "unanswered": 0,
        })
        for bounds in ((start, start), (end, start), (start, start + 93 * 86400 + 1), (-1, 0),
                       ("bad", end), (10**30, 10**30 + 1)):
            with self.subTest(bounds=bounds):
                self.assertEqual(self.report(*bounds).status_code, 422)
        self.assertEqual(self.report(start, start + 93 * 86400).status_code, 200)

    def test_closed_and_open_waits_and_legacy_urgent_signals(self):
        self.login("coordinator")
        start = self.now - 7200
        end = start + 60
        # Times below are seconds since each ticket's own arrival.
        fixtures = [
            (0, 1, 600, 600, None),       # Current urgent flag only.
            (1, 0, 601, 3601, None),      # Was urgent twice; now downgraded.
            (2, 0, 3600, 3600, None),     # Only an old urgent notification remains.
            (3, 1, None, None, 3600),     # Closed at one hour without a recorded read or reply.
            (4, 1, 3601, None, 3602),     # Closed after one hour without a recorded reply.
            (5, 1, None, None, None),     # Still waiting.
            (6, 0, None, None, None),     # Model suggested level four, no human marked it.
            (-1, 1, 1, 1, None),          # Before the period.
            (60, 1, 1, 1, None),          # At its exclusive end.
        ]
        ids = []
        with db.connect(write=True) as conn:
            for offset, urgent, read_delay, reply_delay, close_delay in fixtures:
                created = start + offset
                stamps = [created + delay if delay is not None else None
                          for delay in (read_delay, reply_delay, close_delay)]
                ids.append(conn.execute(
                    """INSERT INTO tickets (guest_token, created_at, urgent, first_read_at, first_reply_at, closed_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (f"case-{offset}", created, urgent, *stamps),
                ).lastrowid)
            for index, value in enumerate((1, 0, 1, 0)):
                conn.execute("INSERT INTO priority_history (ticket_id, urgent, changed_at, actor) VALUES (?, ?, ?, ?)",
                             (ids[1], value, end + index, "volunteer"))
            for ticket_id in (ids[1], ids[1], ids[2]):
                conn.execute("INSERT INTO outbox (ticket_id, kind, created_at, next_attempt_at) VALUES (?, 'urgent', ?, ?)",
                             (ticket_id, end, end))
            message_id = conn.execute(
                """INSERT INTO messages (ticket_id, sender, body, sent_at, request_id)
                   VALUES (?, 'guest', 'Fixture only', ?, 'fixture-id')""", (ids[6], start + 6),
            ).lastrowid
            conn.execute("INSERT INTO rag_reviews (message_id, ticket_id, state, level) VALUES (?, ?, 'suggested', 4)",
                         (message_id, ids[6]))

        self.assertEqual(self.report(start, end).json(), {
            "start": start, "end": end, "as_of": self.now, "total": 7, "urgent": 6,
            "read_within_10m": 1, "reply_within_10m": 1, "read_over_1h": 2, "reply_over_1h": 3,
            "unread": 2, "unanswered": 3,
        })

    def test_followup_after_period_counts_in_the_arrival_shift(self):
        self.login("coordinator")
        created = self.now - 3600
        with patch.object(site.time, "time", return_value=created):
            ticket = self.browser.post("/api/chat/urgent").json()["ticket"]
        path = f"/api/staff/tickets/{ticket['id']}"
        start, end = created - 10, created + 10
        at_hour = self.report(start, end).json()
        self.assertEqual((at_hour["unread"], at_hour["read_over_1h"], at_hour["reply_over_1h"]), (1, 0, 0))

        with patch.object(site.time, "time", return_value=self.now + 1):
            self.browser.post(path + "/take").raise_for_status()
            self.browser.post(path + "/priority", json={"urgent": False}).raise_for_status()
            self.browser.post(path + "/message", json={"request_id": "test-reply", "body": "Ответ"}).raise_for_status()
            self.browser.post(path + "/close").raise_for_status()
            report = self.report(start, end).json()
        self.assertEqual((report["urgent"], report["unread"], report["unanswered"]), (1, 0, 0))
        self.assertEqual((report["read_over_1h"], report["reply_over_1h"]), (1, 1))
        self.assertEqual(self.report(end, self.now + 60).json()["urgent"], 0)
