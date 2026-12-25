"""Negative-path tests against real ZEUS scripts without remote calls or credentials."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
OPERATOR = ROOT / "scripts" / "zeus-full-termux.sh"
CYCLE = ROOT / "scripts" / "zeus-cycle.sh"


class ZeusOperatorGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="zeus-guard-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.env = os.environ.copy()
        for name in ("GH_PAT", "GITHUB_TOKEN", "EVE_L0_DISPATCH_KEY"):
            self.env.pop(name, None)
        self.env.update(ZEUS_HOME=str(self.work / "state"),
                        ZEUS_REPOS_DIR=str(self.work / "repos"),
                        ZEUS_MODE="observe")

    def execute(self, script, *args, env=None, stdin=""):
        return subprocess.run(
            ["bash", str(script), *args], cwd=self.work,
            env=env or self.env, input=stdin, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=15, check=False)

    def assert_no_cycle_receipts(self):
        self.assertFalse((self.work / ".zeus" / "receipts").exists())

    def test_help_is_read_only(self):
        r = self.execute(OPERATOR, "help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ZEUS Full Termux Operator", r.stdout)

    def test_doctor_redacts_token(self):
        env = self.env.copy()
        token = "test-placeholder-DO-NOT-DISCLOSE-2754"
        env["GH_PAT"] = token
        r = self.execute(OPERATOR, "doctor", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("token: present", r.stdout)
        self.assertNotIn(token, r.stdout + r.stderr)

    def test_empty_status_does_not_claim_running_services(self):
        r = self.execute(OPERATOR, "status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("No managed services registered as running", r.stdout)

    def test_unregistered_service_cannot_start(self):
        r = self.execute(OPERATOR, "start", "not-registered", stdin="YES\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not registered", (r.stdout + r.stderr).lower())
        self.assertFalse(list((self.work / "state" / "pids").glob("*.pid")))

    def test_path_traversal_service_name_rejected(self):
        r = self.execute(OPERATOR, "start", "../invalid", stdin="YES\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(list(self.work.rglob("*.pid")))

    def test_invalid_registration_rejected(self):
        r = self.execute(OPERATOR, "register", "../../outside", stdin="bad\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(list((self.work / "state" / "services").glob("*.json")))

    def test_unregistered_service_cannot_stop(self):
        self.assertNotEqual(self.execute(OPERATOR, "stop", "not-registered").returncode, 0)

    def test_unknown_operator_command_rejected(self):
        self.assertEqual(self.execute(OPERATOR, "execute-everything").returncode, 2)

    def test_cycle_requires_three_arguments(self):
        self.assertEqual(self.execute(CYCLE, "some directive").returncode, 2)
        self.assert_no_cycle_receipts()

    def test_cycle_invalid_budgets_rejected_without_network(self):
        for budget in ("0", "-1", "5001", "abc", "1e4"):
            with self.subTest(budget=budget):
                r = self.execute(CYCLE, "observe", "scope", budget)
                self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
                self.assertIn("BLOCKED", r.stderr)
                self.assert_no_cycle_receipts()

    def test_cycle_empty_scope_rejected(self):
        self.assertEqual(self.execute(CYCLE, "observe", " ", "1").returncode, 3)
        self.assert_no_cycle_receipts()

    def test_cycle_oversized_directive_rejected(self):
        self.assertEqual(self.execute(CYCLE, "x" * 1001, "scope", "1").returncode, 3)
        self.assert_no_cycle_receipts()

    def test_cycle_invalid_mode_rejected(self):
        env = self.env.copy()
        env["ZEUS_MODE"] = "full-auto"
        self.assertEqual(self.execute(CYCLE, "observe", "scope", "4", env=env).returncode, 3)
        self.assert_no_cycle_receipts()

    def test_cycle_l0_requires_minimum_units(self):
        env = self.env.copy()
        env["ZEUS_MODE"] = "l0"
        self.assertEqual(self.execute(CYCLE, "observe", "scope", "3", env=env).returncode, 3)
        self.assert_no_cycle_receipts()

    def test_cycle_l0_without_key_rejected(self):
        env = self.env.copy()
        env["ZEUS_MODE"] = "l0"
        r = self.execute(CYCLE, "observe", "scope", "4", env=env)
        self.assertEqual(r.returncode, 3)
        self.assertIn("dispatch key", r.stderr)
        self.assert_no_cycle_receipts()

    def test_cycle_l0_short_key_rejected(self):
        env = self.env.copy()
        env.update(ZEUS_MODE="l0", EVE_L0_DISPATCH_KEY="invalid-short-key")
        r = self.execute(CYCLE, "observe", "scope", "4", env=env)
        self.assertEqual(r.returncode, 3)
        self.assertIn("dispatch key", r.stderr)
        self.assert_no_cycle_receipts()


if __name__ == "__main__":
    unittest.main()
