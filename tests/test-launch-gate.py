#!/usr/bin/env python3
"""Model-free tests of task-wide launch reservations and approval history."""
import concurrent.futures
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

GATE = Path(__file__).resolve().parents[1] / ".agents/scripts/launch-gate.py"


class LaunchGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # LAUNCH_LIMIT=0 keeps the approval-only behaviour; the automatic tests set their own.
        self.env = {**os.environ, "XDG_STATE_HOME": self.tmp.name, "LAUNCH_LIMIT": "0"}
        self.worktree = str(Path(self.tmp.name) / "work")
        Path(self.worktree).mkdir()

    def call(self, task, *args, ok=True):
        result = subprocess.run(["python3", str(GATE), "--task-id", task,
                                 "--worktree", self.worktree, *args],
                                env=self.env, text=True, capture_output=True, check=False)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def approve(self, task, count, model="fixture-model", path="run-agent", reference="user-approval-fixture"):
        return self.call(task, "approve", "--approval-ref", reference,
                         "--provider", "fixture-provider", "--model", model,
                         "--additional-launches", str(count), "--paths", path)

    def reserve(self, task, run, model="fixture-model", path="run-agent", ok=True):
        return self.call(task, "reserve", "--provider", "fixture-provider",
                         "--model", model, "--path", path, "--run-id", run, ok=ok)

    def status(self, task):
        return json.loads(self.call(task, "status").stdout)

    def test_missing_invalid_and_limit(self):
        self.reserve("task-a", "first", ok=False)
        self.approve("task-a", 2)
        self.reserve("task-a", "wrong-model", model="other", ok=False)
        first = self.reserve("task-a", "run-one").stdout.strip()
        data = self.status("task-a")
        self.assertEqual(data["stop"]["reason"], None)
        self.call("task-a", "finish", "--reservation-id", first,
                  "--outcome", "failed")
        second = self.reserve("task-a", "resume-run").stdout.strip()
        data = self.status("task-a")
        self.assertEqual(data["stop"]["reason"], "limit_reached")
        self.assertEqual([r["status"] for r in data["reservations"]], ["failed", "reserved"])
        self.reserve("task-a", "third", ok=False)
        self.call("task-a", "finish", "--reservation-id", second,
                  "--outcome", "interrupted")
        self.assertEqual(len(self.status("task-a")["reservations"]), 2)
        self.approve("task-b", 1)
        self.reserve("task-b", "separate")

    def test_approved_addition_and_explicit_stop(self):
        self.approve("task-a", 1)
        self.reserve("task-a", "first")
        self.approve("task-a", 2, model="second-model", path="run-agent", reference="second-approval")
        data = self.status("task-a")
        self.assertEqual(len(data["approvals"]), 2)
        self.assertEqual(data["stop"]["reason"], None)
        self.reserve("task-a", "next", model="second-model", path="run-agent")
        self.reserve("task-a", "bad-path", model="second-model", path="run-pair", ok=False)
        self.reserve("task-a", "old-model-exhausted", ok=False)
        self.call("task-a", "stop")
        self.reserve("task-a", "stopped", ok=False)
        self.approve("task-a", 1, reference="after-stop-approval")
        self.assertEqual(self.status("task-a")["stop"]["reason"], "explicit_stop")

    def test_parallel_reservations_and_crash_count(self):
        self.approve("shared", 3)
        other_worktree = str(Path(self.tmp.name) / "other-worktree")
        Path(other_worktree).mkdir()
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            outcomes = list(pool.map(lambda n: subprocess.run(
                                         ["python3", str(GATE), "--task-id", "shared",
                                          "--worktree", self.worktree if n % 2 else other_worktree, "reserve",
                                          "--provider", "fixture-provider", "--model", "fixture-model",
                                          "--path", "run-agent", "--run-id", f"run-{n}"],
                                         env=self.env, text=True, capture_output=True, check=False), range(12)))
        self.assertEqual(sum(r.returncode == 0 for r in outcomes), 3)
        self.assertEqual(len(self.status("shared")["reservations"]), 3)
        self.assertTrue(all(r["status"] == "reserved" for r in self.status("shared")["reservations"]))
        self.reserve("shared", "after-crash", ok=False)

    def test_corrupt_state_fails_closed(self):
        self.approve("bad", 1)
        state = Path(self.tmp.name) / "ai-agent-workflow-lite/launch-gate/bad/state.json"
        state.write_text('{"schema_version":1,', encoding="utf-8")
        self.reserve("bad", "first", ok=False)
        self.call("bad", "approve", "--approval-ref", "new", "--provider", "fixture-provider",
                  "--model", "fixture-model", "--additional-launches", "1",
                  "--paths", "run-agent", ok=False)
        self.assertEqual(state.read_text(), '{"schema_version":1,')

    def test_parseable_corruption_fails_closed(self):
        for field in ("approval_at", "finished_at", "approval_index"):
            task = "corrupt-" + field
            self.approve(task, 2)
            reservation = self.reserve(task, "first").stdout.strip()
            self.call(task, "finish", "--reservation-id", reservation, "--outcome", "failed")
            state = Path(self.tmp.name) / "ai-agent-workflow-lite/launch-gate" / task / "state.json"
            data = json.loads(state.read_text())
            if field == "approval_at":
                data["approvals"][0]["at"] = "invalid"
            elif field == "finished_at":
                data["reservations"][0]["finished_at"] = ""
            else:
                data["reservations"][0]["approval_index"] = 10
            state.write_text(json.dumps(data))
            self.reserve(task, "next", ok=False)

    def test_approval_retry_is_idempotent_and_cannot_refill(self):
        self.approve("retry", 1)
        self.reserve("retry", "first")
        self.approve("retry", 1)
        data = self.status("retry")
        self.assertEqual(len(data["approvals"]), 1)
        self.assertEqual(data["stop"]["reason"], "limit_reached")
        self.reserve("retry", "unauthorized-retry", ok=False)

    def test_same_approval_event_cannot_change_parameters(self):
        self.approve("conflict", 1)
        result = self.call("conflict", "approve", "--approval-ref", "user-approval-fixture",
            "--provider", "fixture-provider", "--model", "fixture-model",
            "--additional-launches", "2", "--paths", "run-agent", ok=False)
        self.assertIn("already exists with different parameters", result.stderr)
        self.assertEqual(len(self.status("conflict")["approvals"]), 1)

    def test_concurrent_same_approval_event_is_recorded_once(self):
        command = ["python3", str(GATE), "--task-id", "same-event", "--worktree", self.worktree,
            "approve", "--approval-ref", "one-user-event", "--provider", "fixture-provider",
            "--model", "fixture-model", "--additional-launches", "1", "--paths", "run-agent"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda _: subprocess.run(command, env=self.env,
                capture_output=True, text=True, check=False), range(8)))
        self.assertTrue(all(result.returncode == 0 for result in outcomes))
        self.assertEqual(sum(json.loads(result.stdout)["approval_recorded"] for result in outcomes), 1)
        self.assertEqual(len(self.status("same-event")["approvals"]), 1)
        self.reserve("same-event", "first")
        self.reserve("same-event", "second", ok=False)

    def test_prelaunch_error_is_counted(self):
        self.approve("prelaunch", 1)
        reservation = self.reserve("prelaunch", "pane-failed").stdout.strip()
        self.call("prelaunch", "finish", "--reservation-id", reservation,
                  "--outcome", "prelaunch_error")
        self.assertEqual(self.status("prelaunch")["reservations"][0]["status"], "prelaunch_error")
        self.reserve("prelaunch", "retry", ok=False)

    def test_old_state_with_run_eval_still_loads(self):
        # Issue #134: an approval recorded before run-eval was removed keeps the state readable,
        # but it cannot be spent, and nothing new can name the path.
        self.approve("legacy", 1)
        state = Path(self.tmp.name) / "ai-agent-workflow-lite/launch-gate/legacy/state.json"
        data = json.loads(state.read_text())
        data["approvals"][0]["paths"] = ["run-eval"]
        state.write_text(json.dumps(data))
        self.assertEqual(self.status("legacy")["approvals"][0]["paths"], ["run-eval"])
        self.reserve("legacy", "one", ok=False)
        self.reserve("legacy", "eval", path="run-eval", ok=False)
        self.call("legacy", "approve", "--approval-ref", "eval-approval", "--provider", "fixture-provider",
                  "--model", "fixture-model", "--additional-launches", "1", "--paths", "run-eval", ok=False)
        self.assertEqual(len(self.status("legacy")["approvals"]), 1)

    def test_automatic_allowance_up_to_limit(self):
        # Issue #138: no approval step; each reserve adds one automatic approval while under the limit.
        self.env["LAUNCH_LIMIT"] = "2"
        first = self.reserve("auto", "one").stdout.strip()
        self.reserve("auto", "two", model="second-model")
        data = self.status("auto")
        self.assertEqual([a["reference"] for a in data["approvals"]], ["auto-1", "auto-2"])
        self.assertEqual([a["additional_launches"] for a in data["approvals"]], [1, 1])
        self.assertEqual(data["stop"]["reason"], "limit_reached")
        result = self.reserve("auto", "three", ok=False)
        self.assertIn("task stopped: limit_reached", result.stderr)
        self.call("auto", "finish", "--reservation-id", first, "--outcome", "returned")
        # A recorded approval adds launches beyond the limit.
        self.approve("auto", 1)
        self.assertEqual(self.status("auto")["stop"]["reason"], None)
        self.reserve("auto", "approved")
        self.reserve("auto", "after", ok=False)
        self.assertEqual(len(self.status("auto")["reservations"]), 3)

    def test_automatic_limit_keeps_unused_approvals(self):
        # Reaching the automatic limit with another approval still open does not stop the task.
        self.env["LAUNCH_LIMIT"] = "1"
        self.approve("mixed", 1, model="second-model")
        self.reserve("mixed", "auto-one")
        result = self.reserve("mixed", "auto-two", ok=False)
        self.assertIn("automatic launch limit reached", result.stderr)
        self.assertEqual(self.status("mixed")["stop"]["reason"], None)
        self.reserve("mixed", "approved", model="second-model")
        self.assertEqual(self.status("mixed")["stop"]["reason"], "limit_reached")

    def test_automatic_default_limit_and_invalid_values(self):
        del self.env["LAUNCH_LIMIT"]
        for number in range(6):
            self.reserve("default", f"run-{number}")
        self.reserve("default", "seventh", ok=False)
        self.assertEqual(len(self.status("default")["reservations"]), 6)
        for value in ("-1", "x", "1.5", ""):
            self.env["LAUNCH_LIMIT"] = value
            self.assertIn("LAUNCH_LIMIT", self.reserve("invalid", "one", ok=False).stderr)
        self.assertFalse((Path(self.tmp.name) / "ai-agent-workflow-lite/launch-gate/invalid/state.json").exists())
        # auto- references stay reserved for automatic approvals.
        result = self.call("default", "approve", "--approval-ref", "auto-9", "--provider", "fixture-provider",
                           "--model", "fixture-model", "--additional-launches", "1", "--paths", "run-agent", ok=False)
        self.assertIn("reserved for automatic approvals", result.stderr)

    def test_stop_before_first_launch_blocks_automatic_reserve(self):
        self.env["LAUNCH_LIMIT"] = "6"
        self.call("early-stop", "stop")
        self.assertIn("task stopped: explicit_stop", self.reserve("early-stop", "one", ok=False).stderr)
        self.assertEqual(self.status("early-stop")["reservations"], [])

    def test_old_limit_stop_and_auto_reference_from_old_states(self):
        # A limit stop recorded under the approval-only rules leaves the automatic launches usable.
        self.approve("old-limit", 1)
        self.reserve("old-limit", "one")
        self.assertEqual(self.status("old-limit")["stop"]["reason"], "limit_reached")
        self.env["LAUNCH_LIMIT"] = "1"
        self.reserve("old-limit", "auto")
        self.assertEqual(self.status("old-limit")["stop"]["reason"], "limit_reached")
        # approve used to accept auto- references; the next automatic one takes a free number.
        state = Path(self.tmp.name) / "ai-agent-workflow-lite/launch-gate/old-ref/state.json"
        self.approve("old-ref", 1, model="second-model")
        data = json.loads(state.read_text())
        data["approvals"][0]["reference"] = "auto-1"
        state.write_text(json.dumps(data))
        self.env["LAUNCH_LIMIT"] = "2"
        self.reserve("old-ref", "one")
        self.assertEqual([a["reference"] for a in self.status("old-ref")["approvals"]], ["auto-1", "auto-2"])

    def test_automatic_parallel_reservations_respect_limit(self):
        self.env["LAUNCH_LIMIT"] = "3"
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            outcomes = list(pool.map(lambda n: subprocess.run(
                ["python3", str(GATE), "--task-id", "auto-shared", "--worktree", self.worktree, "reserve",
                 "--provider", "fixture-provider", "--model", "fixture-model",
                 "--path", "run-agent", "--run-id", f"run-{n}"],
                env=self.env, text=True, capture_output=True, check=False), range(10)))
        self.assertEqual(sum(r.returncode == 0 for r in outcomes), 3)
        self.assertEqual(len(self.status("auto-shared")["reservations"]), 3)

    def test_legacy_state_fixture_still_reserves(self):
        state = Path(self.tmp.name) / "ai-agent-workflow-lite/launch-gate/legacy/state.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"schema_version": 1, "task_id": "legacy",
            "unit": "reserved child launch slots", "usage": "unknown", "pricing": "unknown",
            "stop": {"reason": None, "at": None}, "reservations": [],
            "approvals": [{"at": "2026-11-01T00:00:00+00:00", "reference": "old-ref",
                "provider": "fixture-provider", "model": "fixture-model",
                "paths": ["run-agent"], "additional_launches": 1}]}))
        self.reserve("legacy", "first")
        self.reserve("legacy", "second", ok=False)


if __name__ == "__main__":
    unittest.main()
