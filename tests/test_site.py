"""Exercise the site API with isolated browser sessions and a temporary SQLite database."""
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
from pathlib import Path
import asyncio
import json
import os
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import app as triage

# The site and triage run as separate services and both name their entrypoint app.py.
SITE = Path(__file__).resolve().parents[1] / "site"
sys.path.append(str(SITE))
spec = spec_from_file_location("compass_site", SITE / "app.py")
site = module_from_spec(spec)
spec.loader.exec_module(site)

import db
import notifications
import rag_review


class PilotFlow(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.origin = "https://compass.example.test"
        self.enterContext(patch.dict(os.environ, {
            "COMPASS_DB": str(Path(root) / "pilot.sqlite3"),
            "COMPASS_PUBLIC_URL": self.origin, "COMPASS_SMTP_HOST": "",
            "COMPASS_ALERT_SECONDS": "480", "COMPASS_TARGET_SECONDS": "600",
        }))
        db.initialize()
        site.rate_limits.clear()
        self.guest = self.browser()
        self.volunteer = self.staff("volunteer")
        self.coordinator = self.staff("coordinator")

    def browser(self):
        # Call the workers explicitly at each checkpoint to exercise exact timer boundaries.
        client = TestClient(site.app, base_url=self.origin)
        self.addCleanup(client.close)
        return client

    def staff(self, role):
        password = secrets.token_urlsafe(24)
        db.save_staff(role, role, password)
        client = self.browser()
        result = client.post("/api/staff/login", json={"username": role, "password": password})
        self.assertEqual(result.status_code, 200)
        return client

    def test_message_review_assignment_reply_and_restart(self):
        option = self.guest.get("/api/config").json()["options"][0]["children"][0]
        message = {"request_id": "first-message", "body": "Я сейчас в опасности", "option_id": option["id"]}
        result = self.guest.post("/api/chat/message", json=message)
        self.assertEqual(result.status_code, 200)
        self.assertIn("Secure", result.headers["set-cookie"])
        ticket_id = result.json()["ticket"]["id"]
        path = f"/api/staff/tickets/{ticket_id}"
        self.assertEqual(len(self.guest.post("/api/chat/message", json=message).json()["messages"]), 1)
        self.assertIsNone(self.browser().get("/api/chat").json()["ticket"])
        self.assertEqual(self.guest.get("/api/staff/queue").status_code, 401)
        self.assertEqual(self.volunteer.get("/api/coordinator/inbox").status_code, 403)
        self.assertEqual(self.volunteer.post(path + "/read").status_code, 409)

        with TestClient(triage.app) as rag:
            def local_triage(request, timeout):
                response = rag.post("/triage", json=json.loads(request.data))
                response.raise_for_status()
                return BytesIO(response.content)

            with patch.object(rag_review, "urlopen", side_effect=local_triage):
                self.assertTrue(rag_review.process_next_review())
                self.assertFalse(rag_review.process_next_review())
        ticket = self.volunteer.get("/api/staff/queue").json()["tickets"][0]
        self.assertEqual((ticket["rag_state"], ticket["rag_level"], ticket["urgent"]), ("suggested", 4, 0))
        self.assertNotIn("rag_level", self.guest.get("/api/chat").json()["ticket"])

        self.guest.post("/api/chat/message", json={"request_id": "followup-id", "body": "Вымышленное уточнение"})
        with patch.object(rag_review, "urlopen", side_effect=OSError("Offline")):
            self.assertTrue(rag_review.process_next_review())
        ticket = self.volunteer.get("/api/staff/queue").json()["tickets"][0]
        self.assertEqual((ticket["rag_state"], ticket["rag_level"]), ("manual", None))

        self.assertEqual(self.volunteer.post(path + "/take").status_code, 200)
        self.assertEqual(self.volunteer.post(path + "/read").status_code, 200)
        reply = {"request_id": "staff-reply", "body": "Учебный ответ волонтёра"}
        self.volunteer.post(path + "/message", json=reply).raise_for_status()
        self.volunteer.post(path + "/message", json=reply).raise_for_status()
        self.volunteer.post(path + "/close").raise_for_status()
        db.initialize()  # Restart with the same volume, preserving accounts, messages and sessions.
        with TestClient(site.app, base_url=self.origin) as restarted:
            restarted.cookies.update(self.guest.cookies)
            restored = restarted.get("/api/chat").json()
        self.assertEqual(len(restored["messages"]), 3)
        self.assertEqual(restored["messages"][-1]["body"], reply["body"])
        self.assertIsNotNone(restored["ticket"]["first_reply_at"])
        self.assertIsNotNone(restored["ticket"]["closed_at"])
        self.assertEqual(self.volunteer.get("/api/staff/session").status_code, 200)
        self.assertIsNone(self.guest.post("/api/chat/reset").json()["ticket"])

    def test_model_deadline_leaves_ticket_for_manual_review(self):
        deadline = 1
        self.guest.post("/api/chat/message", json={
            "request_id": "timeout-test", "body": "Где узнать часы работы?",
        }).raise_for_status()

        async def slow_ollama(request):
            self.assertEqual(request.extensions["timeout"]["read"], deadline)
            self.assertEqual(json.loads(request.content)["options"]["num_predict"], 48)
            await asyncio.sleep(deadline + 1)
            return httpx.Response(200, json={"message": {"content": '{"urgency_level": 2}'}})

        with TestClient(triage.app) as rag:
            def local_triage(request, timeout):
                self.assertEqual(timeout, deadline + 10)
                response = rag.post("/triage", json=json.loads(request.data))
                self.assertEqual(response.json()["status"], "model_unavailable")
                return BytesIO(response.content)

            client = httpx.AsyncClient(timeout=deadline, transport=httpx.MockTransport(slow_ollama))
            with (patch.object(triage, "TRIAGE_TIMEOUT_SECONDS", deadline),
                  patch.object(rag_review, "TRIAGE_TIMEOUT_SECONDS", deadline),
                  patch.object(triage.httpx, "AsyncClient", return_value=client) as factory,
                  patch.object(rag_review, "urlopen", side_effect=local_triage)):
                self.assertTrue(rag_review.process_next_review())
                factory.assert_called_once_with(timeout=deadline, trust_env=False)
        self.assertFalse(triage.capacity.locked())
        ticket = self.volunteer.get("/api/staff/queue").json()["tickets"][0]
        self.assertEqual((ticket["rag_state"], ticket["rag_level"], ticket["urgent"]), ("manual", None, 0))

    def test_read_and_first_reply_have_separate_deadlines(self):
        queue = self.volunteer.get("/api/staff/queue").json()
        self.assertEqual((queue["screen_seconds"], queue["alert_seconds"], queue["target_seconds"]),
                         (300, 480, 600))
        with patch.dict(os.environ, {"COMPASS_ALERT_SECONDS": "15", "COMPASS_TARGET_SECONDS": "25"}):
            fast = self.volunteer.get("/api/staff/queue").json()
            self.assertEqual((fast["screen_seconds"], fast["alert_seconds"], fast["target_seconds"]),
                             (9, 15, 25))
        snapshot = self.guest.post("/api/chat/urgent").json()["ticket"]
        self.guest.post("/api/chat/urgent").raise_for_status()
        created = snapshot["created_at"]
        path = f"/api/staff/tickets/{snapshot['id']}"
        self.volunteer.post(path + "/take").raise_for_status()

        def delivered_at(seconds):
            with patch.object(notifications.time, "time", return_value=created + seconds):
                notifications.dispatch_notifications()
            events = self.coordinator.get("/api/coordinator/inbox").json()["events"]
            return sorted(e["kind"] for e in events if e["delivery_channel"] == "demo")

        self.assertEqual(delivered_at(479), ["urgent"])
        self.assertEqual(delivered_at(480), ["urgent", "waiting"])
        with patch.object(site.time, "time", return_value=created + 490):
            self.volunteer.post(path + "/read").raise_for_status()
            self.assertEqual(self.volunteer.post(path + "/close").status_code, 409)
        self.assertEqual(delivered_at(599), ["urgent", "waiting"])
        db.initialize()
        with patch.object(site.time, "time", return_value=created + 600):
            self.assertEqual(self.volunteer.post(path + "/close").status_code, 409)
        self.assertIsNone(self.guest.get("/api/chat").json()["ticket"]["closed_at"])
        self.assertEqual(delivered_at(600), ["reply_overdue", "urgent", "waiting"])
        self.assertEqual(delivered_at(605), ["reply_overdue", "urgent", "waiting"])
        with patch.object(site.time, "time", return_value=created + 606):
            self.volunteer.post(path + "/message", json={
                "request_id": "human-reply", "body": "Ответ волонтёра",
            }).raise_for_status()
            self.volunteer.post(path + "/close").raise_for_status()
        self.assertEqual(self.guest.get("/api/chat").json()["ticket"]["closed_at"], created + 606)

    def test_ordinary_read_ticket_can_close_without_reply(self):
        ticket = self.guest.post("/api/chat/message", json={
            "request_id": "ordinary-message", "body": "Проверка чата",
        }).json()["ticket"]
        path = f"/api/staff/tickets/{ticket['id']}"
        self.volunteer.post(path + "/take").raise_for_status()
        self.volunteer.post(path + "/read").raise_for_status()
        closed = self.volunteer.post(path + "/close")
        closed.raise_for_status()
        self.assertIsNotNone(closed.json()["ticket"]["closed_at"])
        self.assertIsNone(closed.json()["ticket"]["first_reply_at"])

    def test_deadline_survives_worker_restart_and_excludes_on_time_replies(self):
        for delay in (600, 601):
            guest = self.browser()
            ticket = guest.post("/api/chat/message", json={
                "request_id": "normal-request", "body": "Тестовый вопрос",
            }).json()["ticket"]
            path = f"/api/staff/tickets/{ticket['id']}"
            self.volunteer.post(path + "/take").raise_for_status()
            with patch.object(site.time, "time", return_value=ticket["created_at"] + delay):
                self.volunteer.post(path + "/message", json={
                    "request_id": "normal-reply", "body": "Тестовый ответ",
                }).raise_for_status()
                self.volunteer.post(path + "/close").raise_for_status()
        db.initialize()
        notifications.enqueue_waiting(ticket["created_at"] + 1000)
        events = self.coordinator.get("/api/coordinator/inbox").json()["events"]
        self.assertEqual([(e["kind"], e["ticket_id"]) for e in events], [("reply_overdue", ticket["id"])])

    def test_upgrade_preserves_existing_outbox_and_unique_events(self):
        ticket = self.guest.post("/api/chat/urgent").json()["ticket"]
        with db.connect(write=True) as conn:
            conn.execute("ALTER TABLE outbox RENAME TO new_outbox")
            conn.execute(db.OUTBOX_SCHEMA.replace(", 'reply_overdue'", ""))
            conn.execute("INSERT INTO outbox SELECT * FROM new_outbox")
            conn.execute("DROP TABLE new_outbox")
        db.initialize()
        notifications.enqueue_waiting(ticket["created_at"] + 601)
        db.initialize()
        notifications.enqueue_waiting(ticket["created_at"] + 602)
        events = self.coordinator.get("/api/coordinator/inbox").json()["events"]
        self.assertEqual(sorted(e["kind"] for e in events), ["reply_overdue", "urgent", "waiting"])
