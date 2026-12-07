"""Test the local demo's setup against a private, disposable SQLite database."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.append(str(Path(__file__).resolve().parents[1] / "site"))
import db
import demo_accounts


class DemoSetupTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "COMPASS_DB": str(Path(directory) / "demo.sqlite3"),
            "MODEL": "qwen2.5:3b",
            "SITE_PORT": "18001",
        }))
        db.initialize()

    def test_parallel_launch_issues_each_password_once_and_preserves_sessions(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(demo_accounts.create_demo_accounts) for _ in range(2)]
            first, second = sorted((call.result() for call in calls), key=len, reverse=True)
        self.assertEqual(set(first), {"volunteer", "coordinator"})
        self.assertNotEqual(first["volunteer"], first["coordinator"])
        self.assertEqual(second, {})
        with db.connect(write=True) as connection:
            for row in connection.execute("SELECT * FROM staff"):
                name = row["username"]
                self.assertEqual(row["role"], name)
                self.assertEqual(row["password"], db.password_hash(first[name], row["salt"]))
            connection.execute("INSERT INTO staff_sessions VALUES ('session', 'volunteer', 12345)")
        with patch.object(demo_accounts, "urlopen", return_value=BytesIO(b'{"done":true}')):
            with redirect_stdout(StringIO()) as output:
                demo_accounts.main()
        self.assertIn("http://127.0.0.1:18001/volunteer", output.getvalue())
        for password in first.values():
            self.assertNotIn(password, output.getvalue())
        with db.connect() as connection:
            self.assertEqual(connection.execute("SELECT token FROM staff_sessions").fetchone()[0], "session")

    def test_mismatched_existing_role_rolls_back_without_resetting_accounts(self):
        db.save_staff("coordinator", "volunteer", "existing-password")
        with self.assertRaises(ValueError):
            demo_accounts.create_demo_accounts()
        with db.connect() as connection:
            rows = connection.execute("SELECT * FROM staff").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["role"], "volunteer")
        self.assertEqual(rows[0]["password"], db.password_hash("existing-password", rows[0]["salt"]))

    def test_load_failure_does_not_issue_credentials(self):
        with patch.object(demo_accounts, "urlopen", return_value=BytesIO(b'{"done":false}')):
            with redirect_stdout(StringIO()) as output, self.assertRaises(SystemExit):
                demo_accounts.main()
        self.assertNotIn("http://127.0.0.1:", output.getvalue())
        with db.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM staff").fetchone()[0], 0)
