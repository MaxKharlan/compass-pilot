import asyncio
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import httpx
from fastapi.testclient import TestClient

import app as rag
import shadow_observer as observer


AsyncClient = httpx.AsyncClient
SHADOW_URL = "http://127.0.0.1:11435"
SHADOW_ROUTE = "/v1/shadow/triage"


def model_answer(content):
    return httpx.Response(200, json={"message": {"content": content}})


def mock_client(handle):
    return patch.object(rag.httpx, "AsyncClient", side_effect=lambda **kwargs: AsyncClient(
        transport=httpx.MockTransport(handle), **kwargs,
    ))


class ShadowAPI(unittest.IsolatedAsyncioTestCase):
    async def test_shadow_contention_keeps_baseline_available(self):
        entered = asyncio.Event()
        release = asyncio.Event()

        async def model(request):
            payload = json.loads(request.content)
            if request.url.port == 11435:
                self.assertEqual(payload["model"], "qwen2.5:7b")
                self.assertEqual(payload["format"], rag.SHADOW_SCHEMA)
                self.assertFalse(payload["stream"])
                self.assertEqual(payload["keep_alive"], "5m")
                self.assertEqual(payload["options"], {
                    "temperature": 0, "seed": 42, "num_ctx": 4096, "num_predict": 48,
                })
                self.assertEqual(payload["messages"][0], {
                    "role": "system", "content": rag.SHADOW_SYSTEM,
                })
                self.assertEqual(json.loads(payload["messages"][1]["content"]), {
                    "example_cases": [], "first_message": "Проверка.",
                })
                entered.set()
                await release.wait()
                return model_answer('{"urgency_level": 4}')
            self.assertEqual(request.url.port, 11434)
            self.assertEqual(payload["model"], "qwen2.5:3b")
            return model_answer('{"urgency_level": 2}')

        with patch.multiple(rag, SHADOW_OLLAMA=SHADOW_URL, OLLAMA="http://ollama:11434",
                            MODEL="qwen2.5:3b"), mock_client(model):
            async with AsyncClient(transport=httpx.ASGITransport(app=rag.app),
                                   base_url="http://test") as client:
                first = asyncio.create_task(client.post(SHADOW_ROUTE, json={"message": "Проверка."}))
                try:
                    await asyncio.wait_for(entered.wait(), 2)
                    baseline = await client.post("/triage", json={"message": "How do I apply?"})
                    self.assertEqual(set(baseline.json()), {
                        "urgency_level", "status", "requires_human_review", "sources",
                    })
                    self.assertEqual(baseline.json()["urgency_level"], 2)
                    self.assertEqual(baseline.json()["status"], "model_suggestion")
                    self.assertTrue(baseline.json()["requires_human_review"])
                    busy = await asyncio.gather(*[
                        client.post(SHADOW_ROUTE, json={"message": "Синтетическая реплика"})
                        for _ in range(9)
                    ])
                    self.assertEqual([item.json()["status"] for item in busy], ["model_busy"] * 9)
                    self.assertFalse(first.done())
                finally:
                    release.set()
                    answer = await first
                self.assertEqual(answer.json()["urgency_level"], 4)
                self.assertEqual(answer.json()["status"], "ok")


class ShadowErrors(unittest.TestCase):
    def test_disabled_and_shared_ollama_target(self):
        client = TestClient(rag.app)
        with patch.object(rag, "SHADOW_OLLAMA", ""):
            self.assertEqual(client.post(SHADOW_ROUTE, json={"message": "Привет"}).status_code, 404)
        with patch.multiple(rag, SHADOW_OLLAMA="http://localhost:11434", OLLAMA="http://127.0.0.1:11434"):
            self.assertEqual(client.post(SHADOW_ROUTE, json={"message": "Привет"}).json()["status"],
                             "misconfigured")
        self.assertEqual(client.get("/health").json(), {"status": "ok", "examples": 256})

    def test_null_malformed_timeout_and_unavailable(self):
        def timeout(request):
            raise httpx.ReadTimeout("fake", request=request)

        cases = [
            (lambda _: model_answer('{"urgency_level": null}'), "insufficient_context"),
            (lambda _: model_answer('{"urgency_level": true}'), "invalid_response"),
            (lambda _: model_answer('{"urgency_level": 4, "extra": 0}'), "invalid_response"),
            (timeout, "model_timeout"),
            (lambda _: httpx.Response(404), "model_unavailable"),
        ]
        with patch.object(rag, "SHADOW_OLLAMA", SHADOW_URL):
            client = TestClient(rag.app)
            for handle, state in cases:
                with self.subTest(state=state), mock_client(handle):
                    data = client.post(SHADOW_ROUTE, json={"message": "Привет"}).json()
                    self.assertEqual(data["status"], state)
                    self.assertIsNone(data["urgency_level"])
                    baseline = client.post("/triage", json={"message": "Hello!"}).json()
                    self.assertEqual(baseline, rag.result(None, "insufficient_context"))


class Observer(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name, "compass.sqlite3")
        self.target = Path(temp.name, "review.sqlite3")
        with closing(sqlite3.connect(self.source)) as live:
            live.executescript("""
                PRAGMA journal_mode = WAL;
                CREATE TABLE messages (id INTEGER PRIMARY KEY, ticket_id, sender, body);
                CREATE TABLE rag_reviews (message_id INTEGER PRIMARY KEY, ticket_id, level);
                CREATE TABLE tickets (id INTEGER PRIMARY KEY, urgent, created_at);
                CREATE TABLE outbox (id INTEGER PRIMARY KEY, kind);
                INSERT INTO tickets VALUES (7, 0, 10);
                INSERT INTO outbox VALUES (70, 'waiting');
            """)
        self.add_message(1, "Историческое сообщение")
        self.output = observer.open_results(self.target, self.source)
        self.addCleanup(self.output.close)
        observer.initialize(self.source, self.output)

    def add_message(self, ident, text):
        with closing(sqlite3.connect(self.source)) as live, live:
            live.execute("INSERT INTO messages VALUES (?, 7, 'guest', ?)", (ident, text))
            live.execute("INSERT INTO rag_reviews VALUES (?, 7, NULL)", (ident,))

    def job(self, ident):
        return self.output.execute("""
            SELECT attempt_count, last_error, next_retry_at FROM shadow_jobs WHERE message_id=?
        """, (ident,)).fetchone()

    def process(self, response, now):
        with patch.object(observer, "time", return_value=now), patch.object(
            observer, "request_review", return_value=("qwen2.5:7b", "prompt_only-v1", *response),
        ) as review:
            return observer.process_next(self.source, self.output, "ignored"), review.call_args

    def test_restart_skips_history_and_keeps_delayed_decision_on_origin(self):
        self.assertIsNone(observer.next_review(self.source, self.output))
        self.add_message(2, "Новая реплика 2")
        self.add_message(3, "Более поздняя реплика 3")
        self.assertEqual(self.process(("model_timeout", None), 10)[0], "scheduled")
        self.assertEqual(self.job(2), (1, "model_timeout", 11))
        with closing(observer.open_results(self.target, self.source)) as restarted:
            observer.initialize(self.source, restarted)
            with patch.object(observer, "time", return_value=10.5), patch.object(
                observer, "request_review", return_value=("qwen2.5:7b", "prompt_only-v1", "ok", 2),
            ) as review:
                self.assertEqual(observer.process_next(self.source, restarted, "ignored"), "recorded")
                review.assert_called_once_with("ignored", "Более поздняя реплика 3")
                self.assertEqual(observer.process_next(self.source, restarted, "ignored"), "idle")
        self.assertEqual(self.process(("ok", 4), 11)[0], "recorded")
        self.assertEqual(self.job(2), (2, "model_timeout", None))
        self.assertEqual(self.job(3), (1, None, None))
        self.assertEqual(self.output.execute("""
            SELECT message_id, ticket_id, status, urgency_level FROM shadow_reviews ORDER BY message_id
        """).fetchall(), [(2, 7, "ok", 4), (3, 7, "ok", 2)])
        with closing(sqlite3.connect(self.source)) as live:
            self.assertEqual(live.execute("SELECT level FROM rag_reviews ORDER BY message_id").fetchall(),
                             [(None,), (None,), (None,)])
            self.assertEqual(live.execute("SELECT urgent FROM tickets").fetchall(), [(0,)])
            self.assertEqual(live.execute("SELECT kind FROM outbox").fetchall(), [("waiting",)])

    def test_duplicate_delivery_and_rollback(self):
        self.add_message(2, "Новая реплика")
        for state in ("disabled", "misconfigured"):
            self.assertEqual(self.process((state, None), 10)[0], state)
            self.assertEqual(self.job(2), (0, state, None))
        repeated_job = observer.next_review(self.source, self.output)
        with patch.object(observer, "next_review", return_value=repeated_job):
            self.process(("ok", 2), 11)
            self.process(("model_timeout", None), 12)
        self.assertEqual(self.output.execute("SELECT urgency_level FROM shadow_reviews").fetchall(), [(2,)])
        self.assertEqual(self.job(2), (1, "misconfigured", None))

    def test_busy_retries_do_not_consume_attempts_and_null_is_final(self):
        self.add_message(2, "Привет")
        for now in (10, 11, 12, 13):
            self.assertEqual(self.process(("model_busy", None), now)[0], "scheduled")
            self.assertEqual(self.job(2), (0, "model_busy", now + 1))
            self.assertEqual(self.process(("ok", 4), now + 0.5), ("idle", None))
        self.assertEqual(self.process(("insufficient_context", None), 14)[0], "recorded")
        self.assertEqual(self.job(2), (1, "model_busy", None))
        self.assertEqual(self.output.execute("SELECT status,urgency_level FROM shadow_reviews").fetchall(),
                         [("insufficient_context", None)])

    def test_temporary_outcomes_exhaust_after_three_attempts(self):
        self.add_message(2, "Новая реплика")
        self.assertEqual(self.process(("shadow_http_503", None), 10)[0], "scheduled")
        self.assertEqual(self.job(2), (1, "shadow_http_503", 11))
        self.assertEqual(self.process(("shadow_api_timeout", None), 11)[0], "scheduled")
        self.assertEqual(self.job(2), (2, "shadow_api_timeout", 14))
        self.assertEqual(self.process(("ok", 4), 13), ("idle", None))
        self.assertEqual(self.process(("model_unavailable", None), 14)[0], "recorded")
        self.assertEqual(self.job(2), (3, "model_unavailable", None))
        self.assertEqual(self.output.execute("SELECT status,urgency_level FROM shadow_reviews").fetchall(),
                         [("retry_exhausted", None)])
        self.assertEqual(self.process(("ok", 4), 15), ("idle", None))

    def test_pause_keeps_other_messages_queued_until_config_recovers(self):
        self.add_message(2, "Старая реплика")
        self.add_message(3, "На паузе")
        self.add_message(4, "Более новая реплика")
        self.assertEqual(self.process(("model_timeout", None), 10)[0], "scheduled")
        self.assertEqual(self.process(("misconfigured", None), 10.1)[0], "misconfigured")
        self.assertEqual(self.process(("disabled", None), 12)[0], "disabled")
        self.assertEqual(self.job(2), (1, "model_timeout", 11))
        self.assertIsNone(self.job(4))
        outcome, call = self.process(("ok", 2), 13)
        self.assertEqual((outcome, call.args[1]), ("recorded", "На паузе"))
        outcome, call = self.process(("ok", 3), 13)
        self.assertEqual((outcome, call.args[1]), ("recorded", "Старая реплика"))

    def test_http_and_connection_errors_are_distinguished(self):
        for error, expected in (
            (HTTPError("ignored", 404, "", None, None), "disabled"),
            (HTTPError("ignored", 503, "", None, None), "shadow_http_503"),
            (HTTPError("ignored", 422, "", None, None), "shadow_http_error"),
            (URLError(TimeoutError()), "shadow_api_timeout"),
            (URLError(ConnectionRefusedError()), "shadow_api_unavailable"),
        ):
            with self.subTest(expected=expected), patch.object(observer.OPENER, "open", side_effect=error):
                self.assertEqual(observer.request_review("http://127.0.0.1", "тест")[2], expected)

    def test_existing_database_keeps_watermark_and_result_but_fills_gap(self):
        self.add_message(2, "Пропущенная реплика")
        self.add_message(3, "Уже оценена")
        with self.output:
            self.output.execute("DROP TABLE shadow_jobs")
            self.output.execute("INSERT INTO shadow_reviews VALUES (3, 7, NULL, NULL, 'ok', 4, 25)")
        observer.initialize(self.source, self.output)
        self.assertEqual(self.output.execute("SELECT first_message_id FROM shadow_source").fetchone(), (1,))
        self.assertEqual(self.process(("ok", 2), 10)[0], "recorded")
        self.assertEqual(self.process(("ok", 1), 11), ("idle", None))
        self.assertEqual(self.output.execute("""
            SELECT message_id,urgency_level,duration_ms FROM shadow_reviews WHERE message_id=3
        """).fetchone(), (3, 4, 25))
        self.assertIsNone(self.job(3))

    def test_source_and_output_are_separate(self):
        with self.assertRaises(ValueError):
            observer.open_results(self.source, self.source)
        new_source = self.source.with_name("another.sqlite3")
        self.source.rename(new_source)
        with closing(sqlite3.connect(self.source)) as live:
            live.execute("CREATE TABLE rag_reviews (message_id INTEGER PRIMARY KEY)")
        with self.assertRaises(ValueError):
            observer.initialize(self.source, self.output)
