"""Exercise the two final-test modes using unrelated strings and a fake HTTP response."""
import contextlib
import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("final_runner", ROOT / "validation/final/run.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

FIXTURE = (b"id,text,review_now,rationale\n"
           b"1,fixture-bronze,yes,fixture\n2,fixture-orange,yes,fixture\n"
           b"3,fixture-silver,no,fixture\n4,fixture-purple,unknown,fixture\n")
FAKE_SERVER = '''
import io, json, urllib.request

def respond(req, timeout):
    message = json.loads(req.data)
    assert set(message) == {'message'} and req.full_url == 'http://127.0.0.1:8000/triage'
    status, level = {'fixture-bronze': ('model_suggestion', 4), 'fixture-orange': ('model_busy', None),
                     'fixture-silver': ('urgent_rule', 4), 'fixture-purple': ('insufficient_context', None)}[message['message']]
    return io.BytesIO(json.dumps({'status': status, 'urgency_level': level, 'requires_human_review': True}).encode())

urllib.request.urlopen = respond
'''


class FinalHoldoutTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.here = Path(tmp.name)
        (self.here / "cases.csv").write_bytes(FIXTURE)
        self.manifest = json.loads((runner.HERE / "manifest.json").read_text())
        self.manifest["files_sha256"]["validation/final/cases.csv"] = hashlib.sha256(FIXTURE).hexdigest()
        self.manifest["label_counts"] = {"yes": 2, "no": 1, "unknown": 1}
        (self.here / "manifest.json").write_text(json.dumps(self.manifest))
        self.cases = list(csv.DictReader(io.StringIO(FIXTURE.decode())))
        self.observed = {**self.manifest["candidate"], "ollama_version": "test", "transport": "tcp", "loaded_vram_bytes": 0}
        self.result = self.here / "result"
        self.worker_popen = subprocess.Popen
        for key, value in (("HERE", self.here), ("RESULT", self.result)):
            mock = patch.object(runner, key, value)
            mock.start()
            self.addCleanup(mock.stop)

    def fake_worker(self, command, **kwargs):
        self.assertEqual(command[:6], ["docker", "exec", "-i", "container", "python", "-c"])
        return self.worker_popen([sys.executable, "-c", FAKE_SERVER + command[6], *command[7:]], **kwargs)

    def test_scoring_and_request_shape_on_disposable_inputs(self):
        dest = self.here / "copy"
        with (patch.object(subprocess, "check_output", return_value="container image\n"),
              patch.object(runner, "snapshot", return_value=self.observed),
              patch.object(subprocess, "Popen", self.fake_worker), contextlib.redirect_stdout(io.StringIO())):
            runner.run("test", self.manifest, dest, official=False)
        table = (dest / "summary.md").read_text()
        self.assertIn("1/2 (50.0%) | ≥ 95%", table)
        self.assertIn("1/2 (50.0%) | ≥ 50%", table)
        self.assertIn("Технические отказы | 1/4", table)
        self.assertIn("Переданы на уточнение для `unknown` | 1/1", table)
        self.assertIn("Все условия учебного теста выполнены | нет", table)
        self.assertIn("Внешнее воспроизведение", table)
        self.assertEqual(len((dest / "responses.ndjson").read_text().splitlines()), 4)
        self.assertFalse(self.result.exists())

    def test_wrong_version_does_not_consume_official_attempt(self):
        with (patch.object(subprocess, "check_output", return_value="container image\n"),
              patch.object(runner, "snapshot", return_value=self.observed) as snapshot):
            with self.assertRaisesRegex(SystemExit, "Candidate differs"):
                runner.run("test", self.manifest, self.result, official=True)
            self.assertFalse(self.result.exists())
            self.assertEqual(snapshot.call_count, 1)

    def test_reserved_and_existing_destinations(self):
        for path, official in [(self.result, False), (self.result / "other", False), (self.here, True)]:
            with self.subTest(path=path), self.assertRaises(SystemExit), patch.object(subprocess, "check_output") as inspect:
                runner.run("unused", self.manifest, path, official)
            inspect.assert_not_called()

    def test_changed_csv_rejected_before_probe(self):
        (self.here / "cases.csv").write_bytes(FIXTURE.replace(b"fixture-silver", b"changing-data"))
        with self.assertRaisesRegex(ValueError, "CSV differs"), patch.object(subprocess, "check_output") as inspect:
            runner.run("unused", self.manifest, self.result, True)
        inspect.assert_not_called()
        self.assertFalse(self.result.exists())

    def test_partial_run_keeps_completed_rows(self):
        def stop_after_one(command, **kwargs):
            script = "import json,sys; print(json.dumps(json.loads(sys.stdin.readline())), flush=True)"
            return self.worker_popen([sys.executable, "-c", script], **kwargs)

        with patch.object(subprocess, "Popen", stop_after_one), self.assertRaises((BrokenPipeError, RuntimeError)):
            runner.collect("container", self.cases, self.here)
        self.assertEqual(len((self.here / "responses.ndjson").read_text().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
