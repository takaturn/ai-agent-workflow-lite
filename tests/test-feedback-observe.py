#!/usr/bin/env python3
"""Model-free tests of the user-feedback-review observer (Issue #111)."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
BASE = Path(__file__).resolve().parents[1]
SCRIPT = BASE / ".agents/skills/user-feedback-review/scripts/feedback-observe.py"
spec = importlib.util.spec_from_file_location("feedback_observe", SCRIPT)
observer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observer)


def name(path):
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(path))


def ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat().replace("+00:00", "Z")


class ObserverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.home = Path(tmp.name).resolve()
        cls.repo = cls.home / "ai-agent-workflow-lite"
        subprocess.run(["git", "init", "-q", str(cls.repo)], check=True)
        subprocess.run(["git", "-C", str(cls.repo), "-c", "user.name=t", "-c", "user.email=t@e",
                        "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        cls.listed = cls.home / "elsewhere/wt-listed"
        subprocess.run(["git", "-C", str(cls.repo), "worktree", "add", "-q", "-b", "w1", str(cls.listed)],
                       check=True)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.projects = self.tmp / "projects"
        self.state = self.tmp / "state"
        self.env = dict(os.environ, XDG_STATE_HOME=str(self.state))

    def run_cli(self, *args, env=None):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True,
                              env=env or self.env, cwd=self.listed, check=False)

    def session(self, folder, sid, rows, raw=(), cwd=None):
        path = self.projects / folder / f"{sid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        base = dict(type="user", sessionId=sid, timestamp=ago(hours=1), cwd=str(cwd or self.repo))
        lines = [json.dumps(dict(base, **r)) for r in rows]
        path.write_text("\n".join(lines + list(raw)) + "\n")

    def test_collect_selects_directories_and_utterances(self):
        main = name(self.repo)
        text = lambda t: dict(message=dict(role="user", content=t))
        self.session(main, "aaaaaaaa-1", [
            dict(text("なぜ規則を守らないの"), uuid="u1"),
            dict(text("ありがとう、助かった"), uuid="u2"),
            dict(text("<command-name>/x</command-name>"), uuid="u3"),
            dict(text("Task from Root:\nwork"), uuid="u4"),
            dict(text("引用: Task from Root とは何か"), uuid="u4b"),
            dict(text("[Request interrupted by user]"), uuid="u5"),
            dict(text("meta"), uuid="u6", isMeta=True),
            dict(text("side"), uuid="u7", isSidechain=True),
            dict(text("summary"), uuid="u8", isCompactSummary=True),
            dict(message=dict(content=[dict(type="tool_result", content="x")]), uuid="u9"),
            dict(message=dict(content=[dict(type="text", text="ブロックの発言")]), uuid="u10"),
            dict(text("古い発言"), uuid="u11", timestamp=ago(days=10)),
            dict(text("assistant"), uuid="u12", type="assistant"),
            dict(text("x" * 400), uuid="u13"),
            dict(text("bad uuid"), uuid=["x"], timestamp="0001-01-01T00:00:00Z"),
            # Without a uuid, two equal utterances are both counted.
            dict(text("同じ文")), dict(text("同じ文")),
            # A checkout whose path normalises to the same folder name, and a row without cwd.
            dict(text("別の checkout"), uuid="u14", cwd=str(self.repo) + "_other"),
            dict(text("cwd なし"), uuid="u15", cwd=None),
            dict(text("サブディレクトリ"), uuid="u16", cwd=str(self.repo / "tests")),
        ], raw=["{broken", "[1]"])
        # resume copies an utterance into another file of the same session
        self.session(main, "aaaaaaaa-1-resumed", [dict(text("なぜ規則を守らないの"), uuid="u1",
                                                        sessionId="aaaaaaaa-1")])
        self.session(main + "--herdr-worktrees-feature-issue9", "bbbbbbbb-2", [dict(text("進めて"), uuid="b1")])
        self.session(name(self.listed), "cccccccc-3", [dict(text("ok"), uuid="c1")], cwd=self.listed)
        self.session(main + "-2", "dddddddd-4", [dict(text("sibling"), uuid="d1")])
        self.session("-tmp-" + main, "eeeeeeee-5", [dict(text("subject"), uuid="e1")])
        sub = self.projects / main / "aaaaaaaa-1/subagents"
        sub.mkdir(parents=True)
        (sub / "agent.jsonl").write_text(json.dumps(dict(type="user", message=dict(content="sub"))) + "\n")
        gate = self.state / "ai-agent-workflow-lite/launch-gate"
        for task, times in {"t1": [ago(days=1), ago(days=2)], "t2": [ago(days=1)],
                            "t3": [ago(days=20), ago(days=1)]}.items():
            (gate / task).mkdir(parents=True)
            # Approvals recorded with approve count; automatic ones (auto-) do not (Issue #138).
            rows = [dict(reference=f"ask-{n}", at=t) for n, t in enumerate(times)]
            rows += [dict(reference="auto-1", at=ago(days=1)), dict(reference="bad", at="oops")]
            (gate / task / "state.json").write_text(json.dumps(dict(approvals=rows)))

        run = self.run_cli("collect", "--days", "7", "--repo", str(self.listed),
                           "--projects-dir", str(self.projects))
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout)
        texts = [u["text"] for u in out["utterances"]]
        self.assertEqual(sorted(texts), sorted(["なぜ規則を守らないの", "ありがとう、助かった", "ブロックの発言",
                                                "x" * 300, "進めて", "ok", "引用: Task from Root とは何か",
                                                "同じ文", "同じ文", "サブディレクトリ"]))
        self.assertEqual(out["directories"], 3)
        self.assertEqual(out["sessions"], 3)
        self.assertEqual(out["counts"], dict(utterances=10, frustration=1, delight=1))
        self.assertEqual(out["other_cwd_lines"], 2)
        self.assertEqual(out["skipped_lines"], 5)  # two session lines, three approval lines
        self.assertEqual(out["approvals"], dict(tasks=3, tasks_with_multiple=1, total=4))
        # A worktree under the excluded prefix is never read (here the fixture parent stands in
        # for /tmp, because the whole fixture lives under /tmp).
        dirs = observer.session_dirs(self.listed, self.projects, tmp=name(self.listed.parent))
        self.assertEqual(len(dirs), 2)
        self.assertNotIn(name(self.listed), [d.name for d in dirs])
        first = next(u for u in out["utterances"] if u["text"].startswith("なぜ"))
        self.assertEqual(first["session"], "aaaaaaaa")
        self.assertIn("なぜ", first["signals"]["frustration"])
        # Words missed in the 2026-12-13 review (no other signal word in the sentence).
        self.assertEqual(observer.signals("この結果には不満があります。やり直して")["frustration"],
                         ["不満", "やり直して"])
        self.assertEqual(observer.signals("この説明では不十分です")["frustration"], ["不十分"])

    def test_collect_without_records_and_bad_state(self):
        run = self.run_cli("collect", "--days", "7", "--repo", str(self.repo),
                           "--projects-dir", str(self.projects))
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout)
        self.assertEqual((out["directories"], out["sessions"], out["approvals"]["total"]), (0, 0, 0))
        for command in (["collect", "--projects-dir", str(self.projects)], ["mark"]):
            for bad in ("relative", str(self.repo / "state")):  # relative, or inside a Git working tree
                run = self.run_cli(*command, env=dict(self.env, XDG_STATE_HOME=bad))
                self.assertEqual(run.returncode, 1, (command, bad))
                self.assertIn("XDG_STATE_HOME", run.stderr)
        self.assertFalse((self.repo / "state").exists())
        # Inherited GIT_* variables do not change the answer (a broken or relative GIT_DIR, a ceiling).
        inside = self.repo / "sub"
        inside.mkdir(exist_ok=True)
        for extra in ({"GIT_DIR": str(self.tmp / "missing")}, {"GIT_DIR": ".git", "GIT_WORK_TREE": str(self.repo)},
                      {"GIT_CEILING_DIRECTORIES": str(self.repo)}):
            run = self.run_cli("mark", env=dict(self.env, XDG_STATE_HOME=str(inside / "state"), **extra))
            self.assertEqual(run.returncode, 1, (extra, run.stdout))
            self.assertIn("XDG_STATE_HOME", run.stderr)
            self.assertFalse((inside / "state").exists(), extra)
        # Without --projects-dir, sessions come from $CLAUDE_CONFIG_DIR/projects.
        config = self.tmp / "config"
        path = config / "projects" / name(self.repo) / "ffffffff-6.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(type="user", sessionId="ffffffff-6", timestamp=ago(hours=1), uuid="f1",
                                        cwd=str(self.repo),
                                        message=dict(role="user", content="設定の場所"))) + "\n")
        run = self.run_cli("collect", "--days", "7", "--repo", str(self.repo),
                           env=dict(self.env, CLAUDE_CONFIG_DIR=str(config)))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)["sessions"], 1)

    def test_due_and_mark(self):
        due = lambda **kw: self.run_cli("due", **kw)
        self.assertIn("user-feedback-review", due().stdout)
        run = self.run_cli("mark")
        self.assertEqual(run.returncode, 0, run.stderr)
        record = self.state / "ai-agent-workflow-lite/feedback-review/last-review.json"
        self.assertEqual(json.loads(record.read_text())["version"], 1)
        self.assertEqual(record.stat().st_mode & 0o777, 0o600)
        self.assertEqual(due().stdout, "")
        for value in ("{", json.dumps(dict(version=1, reviewed_at=ago(days=7, seconds=1)))):
            record.write_text(value)
            self.assertIn("user-feedback-review", due().stdout)
        now = datetime.now(timezone.utc)
        for value, due_now in ((dict(version=1, reviewed_at=(now - timedelta(days=7)).isoformat()), True),
                               (dict(version=1, reviewed_at=now.replace(tzinfo=None).isoformat()), True),
                               (dict(version=1), True), (dict(version=2, reviewed_at=now.isoformat()), True),
                               ([1], True), (dict(version=1, reviewed_at=now.isoformat()), False)):
            record.write_text(json.dumps(value))
            self.assertEqual(observer.review_due(record.parents[1], now), due_now, value)
        for bad in (["collect", "--days", "0"], ["collect", "--projects-dir", str(self.projects)], ["mark"]):
            run = self.run_cli(*bad, env=dict(self.env, XDG_STATE_HOME=""))
            self.assertEqual(run.returncode, 1, bad)
        # Any failure: no output, exit code 0.
        quiet = due(env=dict(self.env, XDG_STATE_HOME="relative"))
        self.assertEqual((quiet.returncode, quiet.stdout, quiet.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
