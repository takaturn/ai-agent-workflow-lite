#!/usr/bin/env python3
"""Fixtures for textlint-check.py (Issue #127) with fake npm and node, and the repository's own
textlint rule against hand-made syntax trees (Issue #141); no network or real textlint."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULE = ".agents/tools/textlint/rules/list-item-limits.js"
GUARDED = (".agents/scripts/textlint-check.py", ".agents/config/textlintrc.json",
           ".agents/tools/textlint/package.json", ".agents/tools/textlint/package-lock.json", RULE)
# Feeds a syntax tree on stdin to the rule the way textlint visits it and prints [line, message] pairs.
RULE_HARNESS = """
const rule = require(process.argv[1]);
const reports = [];
const handlers = rule({Syntax: {List: 'List', ListItem: 'ListItem'}, RuleError: function (m) { this.message = m; },
                       report: (node, error) => reports.push([node.loc.start.line, error.message])});
const walk = (node) => { if (handlers[node.type]) handlers[node.type](node); (node.children || []).forEach(walk); };
walk(JSON.parse(require('fs').readFileSync(0, 'utf8')));
console.log(JSON.stringify(reports));
"""

# Each fake records what it saw under $HOME (npm) or the fixture's record dir (node, whose HOME is replaced).
FAKE_NPM = """#!/bin/sh
pwd > "$HOME/npm-cwd"
ls > "$HOME/npm-ls"
env > "$HOME/npm-env"
printf '%s\\n' "$@" > "$HOME/npm-args"
exit "$(cat "$HOME/npm-exit" 2>/dev/null || echo 0)"
"""
FAKE_NODE = """#!/bin/sh
rec=@REC@
pwd > "$rec/node-cwd"
env > "$rec/node-env"
printf '%s\\n' "$@" > "$rec/node-args"
out=
while [ $# -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done
[ -f "$rec/node-result" ] && cp "$rec/node-result" "$out"
exit 0
"""


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


class TextlintCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.repo, self.home, self.bin, self.work = base / "repo", base / "home", base / "bin", base / "work"
        for d in (self.home, self.bin, self.work):
            d.mkdir()
        # A committed copy of the script and its pinned files, so the guard sees a clean main worktree.
        for rel in GUARDED:
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, self.repo / rel)
        git(self.repo, "init", "-q")
        git(self.repo, "add", ".")
        git(self.repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "fixture")
        self.script = self.repo / GUARDED[0]
        for name, text in (("npm", FAKE_NPM), ("node", FAKE_NODE.replace("@REC@", str(self.home)))):
            (self.bin / name).write_text(text)
            (self.bin / name).chmod(0o755)
        (self.work / "a.md").write_text("本文\n", encoding="utf-8")
        (self.work / "b.md").write_text("text\n", encoding="utf-8")
        self.env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "GH_TOKEN": "token-must-not-leak",
                    "npm_config__authToken": "npm-token"}

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self, *files, script=None):
        return subprocess.run([sys.executable, "-I", str(script or self.script), *files], cwd=self.work, env=self.env,
                              capture_output=True, text=True, check=False)

    def result(self, entries):
        (self.home / "node-result").write_text(json.dumps(entries), encoding="utf-8")

    def path(self, name):
        return str((self.work / name).resolve())

    def test_findings_are_printed_one_per_line_and_exit_zero(self):
        a, b = self.path("a.md"), self.path("b.md")
        self.result([{"filePath": a, "messages": [
            {"line": 3, "ruleId": "@textlint-ja/preset-ai-writing/no-ai-list-formatting", "message": "multi\n  line"},
            {"line": 5, "ruleId": "sentence-length", "message": "long"}]},
            {"filePath": b, "messages": []}])
        out = self.run_check("a.md", "b.md")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.splitlines(), ["a.md:3:no-ai-list-formatting multi line", "a.md:5:sentence-length long"])
        self.assertEqual(out.stderr, "")
        # npm ci from the lockfile only, scripts off, no secrets passed on.
        self.assertEqual((self.home / "npm-args").read_text().split(), ["ci", "--ignore-scripts", "--no-audit", "--no-fund"])
        self.assertEqual((self.home / "npm-ls").read_text().split(), ["package-lock.json", "package.json"])
        npm_env = (self.home / "npm-env").read_text().splitlines()
        self.assertNotIn("GH_TOKEN=token-must-not-leak", npm_env)
        self.assertIn("npm_config_ignore_scripts=true", npm_env)
        self.assertIn("npm_config__authToken=npm-token", npm_env)  # npm ci may need registry auth
        # textlint (the fetched code) runs in the install dir with neither the secret nor the real HOME.
        tools = Path((self.home / "npm-cwd").read_text().strip())
        self.assertEqual((self.home / "node-cwd").read_text().strip(), str(tools))
        node_env = (self.home / "node-env").read_text().splitlines()
        self.assertNotIn("GH_TOKEN=token-must-not-leak", node_env)
        self.assertFalse([v for v in node_env if v.startswith("npm_config_")])
        self.assertIn(f"HOME={tools.parent / 'home'}", node_env)
        args = (self.home / "node-args").read_text().splitlines()
        self.assertEqual(args[0], str(tools / "node_modules/textlint/bin/textlint.js"))
        self.assertEqual(args[1:5], ["--config", str(self.repo / ".agents/config/textlintrc.json"),
                                     "--rulesdir", str(self.repo / ".agents/tools/textlint/rules")])
        self.assertEqual(args[-2:], [a, b])
        # The temporary install is removed, and nothing is installed next to the files.
        self.assertFalse(tools.parent.exists())
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["a.md", "b.md"])

    def test_no_findings_print_nothing(self):
        self.result([{"filePath": self.path("a.md"), "messages": []}])
        out = self.run_check("a.md")
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def test_failures_exit_three_with_reason_only(self):
        cases = {
            "npm fails": ("install-failed", lambda: (self.home / "npm-exit").write_text("1")),
            "no result": ("textlint-error", lambda: None),
            "malformed result": ("textlint-error", lambda: self.result({"not": "a list"})),
            "missing key": ("textlint-error", lambda: self.result([{"filePath": "x", "messages": [{"line": 1}]}])),
            "file left out": ("not-checked: b.md", lambda: self.result([{"filePath": self.path("a.md"), "messages": []}])),
        }
        for name, (reason, prepare) in cases.items():
            with self.subTest(name):
                for f in ("npm-exit", "node-result"):
                    (self.home / f).unlink(missing_ok=True)
                prepare()
                out = self.run_check("a.md", "b.md")
                self.assertEqual(out.returncode, 3)
                self.assertEqual(out.stdout, "")
                self.assertEqual(out.stderr, f"textlint-check: {reason}\n")

    def test_refuses_outside_the_committed_main_worktree(self):
        self.result([{"filePath": self.path("a.md"), "messages": []}])
        tree = Path(self.tmp.name) / "tree"
        git(self.repo, "worktree", "add", "-q", "--detach", str(tree))
        lock = self.repo / GUARDED[3]
        extra, exclude = lock.parent / "rules/extra.js", self.repo / ".git/info/exclude"

        def add_rule(config=None, ignore=False):
            extra.write_text("")
            if config:
                git(self.repo, "config", *config)
            if ignore:
                exclude.write_text("*.js\n")

        cases = {
            "linked worktree": ("not-main-worktree", tree / GUARDED[0], lambda: None),
            "edited lockfile": ("uncommitted-changes", None, lambda: lock.write_text("{}")),
            # An extra file in the rules directory would be loaded too, even if git hides or ignores it.
            "added rule": ("uncommitted-changes", None, add_rule),
            "hidden added rule": ("uncommitted-changes", None, lambda: add_rule(("status.showUntrackedFiles", "no"))),
            "ignored added rule": ("uncommitted-changes", None, lambda: add_rule(ignore=True)),
        }
        for name, (reason, script, prepare) in cases.items():
            with self.subTest(name):
                # Each case starts from the committed files and config.
                git(self.repo, "checkout", "-q", "--", ".")
                extra.unlink(missing_ok=True)
                exclude.write_text("")
                subprocess.run(["git", "-C", str(self.repo), "config", "--unset", "status.showUntrackedFiles"],
                               capture_output=True, check=False)
                prepare()
                out = self.run_check("a.md", script=script)
                self.assertEqual((out.returncode, out.stdout, out.stderr), (3, "", f"textlint-check: {reason}\n"))
                self.assertFalse((self.home / "npm-args").exists())

    def test_missing_file_exits_two_before_install(self):
        out = self.run_check("a.md", "nope.md")
        self.assertEqual(out.returncode, 2)
        self.assertEqual(out.stderr, "textlint-check: not a file: nope.md\n")
        self.assertFalse((self.home / "npm-args").exists())


def text(value, kind="Str"):
    return {"type": kind, "value": value}


def item(line, *children):
    return {"type": "ListItem", "loc": {"start": {"line": line}}, "children": list(children)}


def bullets(line, *items):
    return {"type": "List", "loc": {"start": {"line": line}}, "children": list(items)}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ListItemLimits(unittest.TestCase):
    def reports(self, *nodes):
        out = subprocess.run(["node", "-e", RULE_HARNESS, str(ROOT / RULE)], capture_output=True, text=True, check=True,
                             input=json.dumps({"type": "Document", "children": list(nodes)}))
        return [tuple(r) for r in json.loads(out.stdout)]

    def test_item_characters(self):
        def para(*children):
            return {"type": "Paragraph", "children": list(children)}

        cases = {
            # 40 characters pass and 41 do not; code spans count, link targets and line breaks do not.
            "40 characters": ([para(text("あ" * 40))], []),
            "41 characters": ([para(text("あ" * 39), text("ab", "Code"))], [(1, "箇条書きの1項目が41字あります（40字まで）。")]),
            "link target": ([para({"type": "Link", "url": "https://example.invalid/" + "x" * 40,
                                    "children": [text("い" * 40)]})], []),
            "line break": ([para(text("う" * 20 + "\n" + "う" * 20))], []),
            # A nested list and a code block are not the item's own text.
            "nested list": ([para(text("え" * 30)), bullets(2, item(2, para(text("お" * 30))))], []),
            "code block": ([para(text("か" * 30)), {"type": "CodeBlock", "value": "x" * 50}], []),
        }
        for name, (children, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.reports(bullets(1, item(1, *children))), expected)

    def test_item_count(self):
        para = {"type": "Paragraph", "children": [text("項目")]}
        self.assertEqual(self.reports(bullets(1, *(item(1 + i, para) for i in range(8)))), [])
        self.assertEqual(self.reports(bullets(1, *(item(1 + i, para) for i in range(9)))),
                         [(1, "箇条書きの項目が9個あります（8個まで）。")])


if __name__ == "__main__":
    unittest.main()
