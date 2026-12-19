#!/usr/bin/env python3
"""Model-free tests of the user-level SessionStart/Stop dispatcher."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
BASE = Path(__file__).resolve().parents[1]
SCRIPT = BASE / ".agents/scripts/root-exit-dispatch.py"
OBSERVER = BASE / ".agents/skills/user-feedback-review/scripts/feedback-observe.py"


class DispatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.repo = self.home / "repo"
        (self.repo / ".agents/scripts").mkdir(parents=True)
        (self.repo / ".agents/scripts/root-exit-check.py").write_text("")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.root = self.home / "state/ai-agent-workflow-lite"
        self.root.mkdir(parents=True)
        self.env = dict(os.environ, XDG_STATE_HOME=str(self.home / "state"),
                        HERDR_ENV="1", HERDR_PANE_ID="pane-a")
        self.work = self.root / "root-exit/session-a/work.json"

    def run_hook(self, mode="stop", active=False, cwd=None, env=None):
        event = dict(hook_event_name="Stop" if mode == "stop" else "SessionStart",
                     session_id="session-a", cwd=str(cwd or self.repo),
                     turn_id="turn-a", stop_hook_active=active)
        run = subprocess.run([sys.executable, "-B", str(SCRIPT), mode], input=json.dumps(event),
                             capture_output=True, text=True, env=env or self.env, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def declare(self, **fields):
        decl = dict(version=2, task_id=None, stop=None, out_of_scope="fixture", work=[], plan=None)
        decl.update(fields)
        if decl["work"]:
            decl.update(out_of_scope=None, plan=dict(
                deliverables=[dict(id="d1", source="item", worker=None)],
                decision="serial", reason="one deliverable"))
        self.work.parent.mkdir(parents=True, exist_ok=True)
        self.work.write_text(json.dumps(decl))

    def child(self, **fields):
        folder = self.root / "repo0000/run.1"
        folder.mkdir(parents=True, exist_ok=True)
        summary = dict(parent_pane_id="pane-a", pane_id="child-a", run_id="run.1", status="running",
                       phase="prompt_wait", root_acceptance="pending", cleanup="retained")
        summary.update(fields)
        (folder / "summary.json").write_text(json.dumps(summary))

    def test_session_start_gives_path_and_session(self):
        context = self.run_hook("session-start")["hookSpecificOutput"]["additionalContext"]
        self.assertIn(str(self.work), context)
        self.assertIn("session-a", context)
        self.assertIn('"version":2', context)
        self.assertIn('"plan":{"deliverables"', context)

    def test_session_start_adds_feedback_notice_only_when_due(self):
        # Issue #111: one line when no valid review record exists or it is 7+ days old.
        notice = "user-feedback-review"
        record = self.root / "feedback-review/last-review.json"
        start = lambda: self.run_hook("session-start")["hookSpecificOutput"]["additionalContext"]
        self.assertIn(notice, start())  # no record
        record.parent.mkdir(parents=True)
        cases = {"broken": ("{", True),
                 "old": (dict(version=1, reviewed_at="2000-01-01T00:00:00+00:00"), True),
                 "future": (dict(version=1, reviewed_at="2999-01-01T00:00:00+00:00"), True),
                 "fresh": (None, False)}
        for name, (value, due) in cases.items():
            with self.subTest(name):
                if value is None:
                    run = subprocess.run([sys.executable, "-B", str(OBSERVER), "mark"], env=self.env,
                                         capture_output=True, text=True, check=False)
                    self.assertEqual(run.returncode, 0, run.stderr)
                else:
                    record.write_text(value if isinstance(value, str) else json.dumps(value))
                context = start()
                self.assertIn(str(self.work), context)
                self.assertEqual(notice in context, due)
        # A missing or broken observer keeps the current text (copied dispatcher, no skill).
        tree = self.home / "copy/.agents/scripts"
        tree.mkdir(parents=True)
        for script in ("root-exit-dispatch.py", "root-exit-check.py"):
            (tree / script).write_text((SCRIPT.parent / script).read_text())
        record.unlink()
        for broken in (None, "raise SystemExit(3)\n"):
            with self.subTest(observer=broken):
                if broken:
                    skill = tree.parent / "skills/user-feedback-review/scripts"
                    skill.mkdir(parents=True, exist_ok=True)
                    (skill / "feedback-observe.py").write_text(broken)
                event = dict(hook_event_name="SessionStart", session_id="session-a", cwd=str(self.repo))
                run = subprocess.run([sys.executable, "-B", str(tree / "root-exit-dispatch.py"), "session-start"],
                                     input=json.dumps(event), capture_output=True, text=True, env=self.env,
                                     check=False)
                context = json.loads(run.stdout)["hookSpecificOutput"]["additionalContext"]
                self.assertIn(str(self.work), context)
                self.assertNotIn(notice, context)
        # The Stop reason never carries the notice, even when due.
        self.assertNotIn(notice, json.dumps(self.run_hook()))

    def test_undeclared_session_ends_normally(self):
        # Declaring work is optional (Issue #136): no work.json, no block, no lock or state written.
        self.assertEqual(self.run_hook(), {})
        self.assertEqual(self.run_hook(active=True), {})
        self.assertFalse((self.work.parent / "continuation.json").exists())
        self.assertFalse((self.work.parent / ".lock").exists())
        # A version 1 declaration with work is still invalid (Issue #63): one repair block, then an error stop.
        self.write_v1()
        self.assertEqual(self.run_hook()["decision"], "block")
        self.assertEqual(self.run_hook(active=True)["stopReason"], "root_exit_check_error")

    def test_deleting_declared_work_does_not_escape(self):
        # Work declared earlier in the session (a Stop saw it) and then deleted: ask once, then stop.
        self.declare(work=[dict(id="tests", kind="root", state="ready")])
        self.assertEqual(self.run_hook()["decision"], "block")
        self.work.unlink()
        self.assertEqual(self.run_hook(active=True)["decision"], "block")
        self.assertEqual(self.run_hook(active=True)["stopReason"], "work_not_declared")

    def test_tracked_work_without_plan(self):
        # Issue #136: plan is optional; without one, added work never triggers a replan.
        def declare(work, plan=None):
            self.declare(work=work)
            decl = json.loads(self.work.read_text())
            decl["plan"] = plan
            self.work.write_text(json.dumps(decl))
        a, b = dict(id="a", kind="root", state="done"), dict(id="b", kind="root", state="done")
        declare([a])
        self.assertEqual(self.run_hook()["stopReason"], "all_declared_checks_complete")
        declare([a, b])
        self.assertEqual(self.run_hook()["stopReason"], "all_declared_checks_complete")
        # Adding a plan later is accepted and checked like any plan.
        declare([a, b], plan=dict(deliverables=[dict(id="d1", source="item", worker=None)],
                                  decision="serial", reason="one deliverable"))
        self.assertEqual(self.run_hook()["stopReason"], "all_declared_checks_complete")
        declare([a, b], plan=dict(deliverables=[], decision="serial", reason="x"))
        self.assertEqual(self.run_hook()["decision"], "block")  # invalid plan: one repair block

    def write_v1(self):
        self.work.parent.mkdir(parents=True, exist_ok=True)
        self.work.write_text(json.dumps(dict(version=1, task_id=None, stop=None, out_of_scope=None,
                                             work=[dict(id="tests", kind="root", state="done")])))

    def test_declared_work_continues_then_completes(self):
        # Migration (Issue #63): with no earlier reminder, a version 1 declaration with
        # work blocks once as invalid, and rewriting it as version 2 lets the turn finish.
        self.write_v1()
        self.assertIn("work.json is invalid", self.run_hook()["reason"])
        self.declare(work=[dict(id="tests", kind="root", state="done")])
        self.assertEqual(self.run_hook(active=True)["stopReason"], "all_declared_checks_complete")
        self.declare(work=[dict(id="tests", kind="root", state="ready")])
        self.assertEqual(self.run_hook()["decision"], "block")
        self.declare(work=[dict(id="tests", kind="root", state="done")])
        self.assertEqual(self.run_hook(active=True),
                         {"continue": False, "stopReason": "all_declared_checks_complete"})

    def test_uncollected_child_run_continues(self):
        self.run_hook("session-start")
        self.declare(out_of_scope="tracked by runs only")
        self.child()
        self.assertIn("collect_result", self.run_hook()["reason"])
        self.child(status="returned", phase="result_collected", root_acceptance="accepted",
                   accepted_by="pane-a", acceptance_note="ok", cleanup="closed", exit_code=0)
        self.assertEqual(self.run_hook(active=True)["continue"], False)

    def test_continuation_cap_and_new_turn_budget(self):
        self.declare(work=[dict(id="tests", kind="root", state="ready")])
        outputs = [self.run_hook(active=i > 0) for i in range(12)]
        self.assertEqual(sum("decision" in o for o in outputs), 10)
        self.assertEqual([o.get("stopReason") for o in outputs[10:]],
                         ["continuation_count_limit", "previous_stop"])
        self.assertEqual(self.run_hook()["decision"], "block")

    def test_explicit_stop_wins(self):
        self.declare(stop="explicit_stop", work=[dict(id="tests", kind="root", state="ready")])
        self.assertEqual(self.run_hook()["stopReason"], "explicit_stop")

    def test_noop_outside_scope(self):
        other = self.home / "other"
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        self.assertEqual(self.run_hook(cwd=other), {})
        self.assertEqual(self.run_hook(env=dict(self.env, HERDR_ENV="0")), {})
        self.child(pane_id="pane-a", parent_pane_id="pane-root")
        self.assertEqual(self.run_hook(), {})
        self.assertEqual(self.run_hook("session-start"), {})

    def test_prior_session_runs_in_reused_pane_are_ignored(self):
        self.child()
        os.utime(self.root / "repo0000/run.1/summary.json", (1, 1))
        self.declare()
        self.assertEqual(self.run_hook()["continue"], False)

    def test_other_root_runs_do_not_affect(self):
        self.declare()
        self.child(parent_pane_id="pane-b", pane_id="child-b")
        self.assertEqual(self.run_hook()["continue"], False)

    def test_corrupt_inputs_fail_closed(self):
        self.work.parent.mkdir(parents=True)
        self.work.write_text("{")
        self.assertIn("invalid", self.run_hook()["reason"])
        self.assertEqual(self.run_hook(active=True)["stopReason"], "root_exit_check_error")
        self.declare()
        (self.work.parent / "continuation.json").write_text("{")
        self.run_hook()  # a new user turn replaces corrupt per-turn state
        (self.work.parent / "continuation.json").write_text("{")
        self.assertEqual(self.run_hook(active=True)["stopReason"], "root_exit_check_error")

    def test_replan_once_when_work_grows_without_plan_change(self):
        """Issue #68 spec 2-4: each case is (setup, expected) after a first Stop."""
        snapshot = self.work.parent / "plan-snapshot.json"
        state = self.work.parent / "continuation.json"
        a, b = dict(id="a", kind="root", state="done"), dict(id="b", kind="root", state="done")
        ready = dict(id="b", kind="root", state="ready")
        waiting = dict(id="b", kind="publish", state="permission")
        other_plan = dict(deliverables=[dict(id="d1", source="item", worker=None),
                                        dict(id="d2", source="new item", worker=None)],
                          decision="serial", reason="two dependent deliverables")

        def declare(work, plan=None, **fields):
            self.declare(work=work, **fields)
            if plan is not None:
                decl = json.loads(self.work.read_text())
                decl["plan"] = plan
                self.work.write_text(json.dumps(decl))

        def ledger(reason):
            folder = self.root / "launch-gate/task-1"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "state.json").write_text(json.dumps(dict(
                schema_version=1, task_id="task-1", unit="reserved child launch slots",
                approvals=[], reservations=[], usage="unknown", pricing="unknown",
                stop=dict(reason=reason, at="2026-11-08T00:00:00+00:00"))))

        def replan(output, ids):
            self.assertEqual(output["decision"], "block")
            steps = json.loads(output["reason"].split("remains. ", 1)[1])
            self.assertEqual(steps[0], {"action": "replan", "work_ids": ids})

        done = {"continue": False, "stopReason": "all_declared_checks_complete"}
        for name in ("first", "same", "grow", "after", "changed", "renamed", "shrink", "stop",
                     "ledger_stop", "bad_item", "deadline", "count", "corrupt_text",
                     "corrupt_keys", "corrupt_types", "null_plan"):
            with self.subTest(name):
                for path in (snapshot, state, self.root / "launch-gate/task-1/state.json"):
                    path.unlink(missing_ok=True)
                declare([a])
                if name == "first":
                    self.assertEqual(self.run_hook(), done)
                    self.assertEqual(json.loads(snapshot.read_text())["work"], ["a"])
                    continue
                self.run_hook()
                if name == "same":
                    self.assertEqual(self.run_hook(), done)
                elif name in ("grow", "after"):
                    declare([a, b])
                    replan(self.run_hook(), ["b"])
                    if name == "after":
                        # Saved before detecting: the same addition is reported once.
                        self.assertEqual(self.run_hook(active=True), done)
                elif name == "changed":
                    declare([a, b], plan=other_plan)
                    self.assertEqual(self.run_hook(), done)
                elif name == "renamed":
                    declare([b])
                    replan(self.run_hook(), ["b"])
                elif name == "shrink":
                    declare([a, b])
                    self.run_hook()
                    declare([a])
                    self.assertEqual(self.run_hook(), done)
                elif name == "stop":
                    declare([a, ready], stop="explicit_stop")
                    self.assertEqual(self.run_hook()["stopReason"], "explicit_stop")
                elif name == "ledger_stop":
                    ledger("explicit_stop")
                    declare([a, ready], task_id="task-1")
                    self.assertEqual(self.run_hook()["stopReason"], "explicit_stop")
                elif name == "bad_item":
                    declare([a, dict(id="b", kind="bogus", state="done")])
                    self.assertEqual(self.run_hook()["stopReason"], "root_exit_check_error")
                    self.assertEqual(json.loads(snapshot.read_text())["work"], ["a"])
                elif name == "deadline":
                    saved = json.loads(state.read_text())
                    state.write_text(json.dumps(dict(saved, started_at=1, deadline=2)))
                    declare([a, waiting])
                    self.assertEqual(self.run_hook(active=True)["stopReason"],
                                     "continuation_time_limit")
                elif name == "count":
                    saved = json.loads(state.read_text())
                    state.write_text(json.dumps(dict(saved, continuations=10)))
                    declare([a, b])
                    self.assertEqual(self.run_hook(active=True)["stopReason"],
                                     "continuation_count_limit")
                elif name.startswith("corrupt"):
                    snapshot.write_text({"corrupt_text": "{",
                                         "corrupt_keys": json.dumps(dict(work=[], plan="x", extra=1)),
                                         "corrupt_types": json.dumps(dict(work=[1], plan=None))}[name])
                    declare([a, b])
                    self.assertEqual(self.run_hook(), done)
                    self.assertEqual(json.loads(snapshot.read_text())["work"], ["a", "b"])
                elif name == "null_plan":
                    self.declare(out_of_scope="nothing tracked")
                    self.run_hook()
                    self.declare(out_of_scope="still nothing")
                    self.assertEqual(self.run_hook()["stopReason"], "declared_out_of_scope")
                    # A version 1 empty declaration has no plan key at all (PR #78 review).
                    self.work.write_text(json.dumps(dict(version=1, task_id=None, stop=None,
                                                         out_of_scope="v1", work=[])))
                    self.assertEqual(self.run_hook()["stopReason"], "declared_out_of_scope")
                    self.child()
                    self.assertIn("collect_result", self.run_hook()["reason"])

    def test_lock_contention_does_not_complete(self):
        import fcntl
        self.declare()
        with open(self.work.parent / ".lock", "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.run_hook()["stopReason"], "root_exit_check_error")


if __name__ == "__main__":
    unittest.main()
