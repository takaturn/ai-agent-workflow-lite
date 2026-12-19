#!/usr/bin/env python3
"""Model-free publication gate tests; all dispatches are local fixture commands.

Since Issue #138 the gate is one call: scan the inputs, then run the command once.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

GATE = Path(__file__).resolve().parents[1]/'.agents/scripts/publication-check.py'


class PublicationFixture(unittest.TestCase):
    """Shared setup only; holding no tests, it runs no case twice (Issue #74)."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.bin = self.root/'bin'
        self.bin.mkdir()
        scanner = self.bin/'gitleaks'
        scanner.write_text('#!/usr/bin/env python3\nimport os,sys\ndata=sys.stdin.buffer.read()\nif os.environ.get("SCAN_CHANGES"): open(os.environ["SCAN_CHANGES"],"w").write("Changed during scan\\n")\nprint("scanner diagnostic must stay private")\nsys.exit(int(os.environ.get("SCAN_EXIT", "0")) or (1 if b"fixture-sensitive" in data else 0))\n')
        scanner.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.bin)+os.pathsep+os.environ['PATH'])
        self.body = self.root/'body.txt'
        self.body.write_text('public fixture\n')
        self.marker = self.root/'published'
        self.command = [sys.executable, '-c', 'from pathlib import Path; import sys; Path(sys.argv[1]).write_text("sent")', str(self.marker)]

    def invoke(self, *extra, command=None):
        return subprocess.run([sys.executable, str(GATE), '--file', str(self.body), *extra, '--', *(command or self.command)],
            env=self.env, cwd=self.root, capture_output=True, text=True, check=False)

    def blocked(self, result, code=None):
        self.assertNotEqual(result.returncode, 0, result.stderr)
        if code is not None:
            self.assertEqual(result.returncode, code, result.stderr)
        self.assertIn('publication blocked', result.stderr)
        self.assertNotIn('diagnostic', result.stdout+result.stderr)
        self.assertFalse(self.marker.exists())


class PublicationTest(PublicationFixture):
    def test_clean_inputs_run_the_command_once(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.marker.read_text(), 'sent')
        self.assertNotIn('diagnostic', result.stdout+result.stderr)
        # No receipt or state is written anywhere.
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['bin', 'body.txt', 'published'])

    def test_inputs_are_required(self):
        result = subprocess.run([sys.executable, str(GATE), '--', *self.command], env=self.env, cwd=self.root,
                                capture_output=True, text=True, check=False)
        self.blocked(result, code=2)

    def test_command_exit_code_is_returned(self):
        result = self.invoke(command=[sys.executable, '-c', 'import sys; sys.exit(7)'])
        self.assertEqual(result.returncode, 7)

    def test_input_changed_during_scan_blocks(self):
        # The scanner rewrites the body synchronously, so only the re-check before running can stop it (#62).
        self.env['SCAN_CHANGES'] = str(self.body)
        self.blocked(self.invoke())
        self.assertEqual(self.body.read_text(), 'Changed during scan\n')

    def test_removed_modes_and_options_are_refused(self):
        for extra in (['prepare'], ['publish'], ['--context-reviewed'], ['--receipt', 'x'],
                      ['--policy-root', str(self.root)], ['--target', 'x']):
            with self.subTest(extra=extra):
                result = subprocess.run([sys.executable, str(GATE), *extra, '--file', str(self.body), '--', *self.command],
                                        env=self.env, cwd=self.root, capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertFalse(self.marker.exists())

    def test_help_before_separator(self):
        # Any -h/--help before -- prints usage and exits 0, even as an option value; nothing is checked or sent.
        for args in (['--help'], ['-h'], ['--file', '-h'], ['--file', str(self.body), '-h', '--', *self.command]):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, str(GATE), *args], env=self.env, cwd=self.root,
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stderr, '')
                for text in ('follows --', 'python3 .agents/scripts/publication-check.py --file'):
                    self.assertIn(text, result.stdout)
                self.assertFalse(self.marker.exists())
        # Without -- and without help the existing error stays.
        result = subprocess.run([sys.executable, str(GATE), '--file', str(self.body)],
            env=self.env, cwd=self.root, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn('separate publication command with --', result.stderr)
        # After -- a --help belongs to the publication command, which receives it.
        command = [sys.executable, '-c', 'from pathlib import Path; import sys; Path(sys.argv[1]).write_text(" ".join(sys.argv[2:]))',
                   str(self.marker), '--help', '-h']
        result = self.invoke(command=command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('follows --', result.stdout)
        self.assertEqual(self.marker.read_text(), '--help -h')

    def test_detection_and_scanner_failure_block_without_output(self):
        self.body.write_text('fixture-sensitive')
        result = self.invoke()
        self.blocked(result)
        self.assertNotIn('fixture-sensitive', result.stdout+result.stderr)
        self.body.write_text('public fixture\n')
        for code in ('1', '2', '127'):
            self.env['SCAN_EXIT'] = code
            self.blocked(self.invoke())
        # A secret only in the command line is scanned too.
        del self.env['SCAN_EXIT']
        self.blocked(self.invoke(command=self.command+['fixture-sensitive']))

    def git_fixture(self):
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        def git(*args):
            return subprocess.check_output(['git', '-c', 'user.name=Fixture', '-c',
                'user.email=fixture@example.invalid', *args], cwd=self.root)
        git('add', 'body.txt'); git('commit', '-qm', 'base')
        return git, git('rev-parse', 'HEAD').decode().strip()

    def test_transient_secret_in_range(self):
        git, base = self.git_fixture()
        self.body.write_text('fixture-sensitive'); git('add', 'body.txt'); git('commit', '-qm', 'temporary')
        self.body.write_text('public fixture\n'); git('add', 'body.txt'); git('commit', '-qm', 'removed')
        self.blocked(self.invoke('--git-range', base+'..HEAD'))
        # A secret only in a commit message is scanned too.
        base = git('rev-parse', 'HEAD').decode().strip()
        git('commit', '-q', '--allow-empty', '-m', 'fixture-sensitive')
        self.blocked(self.invoke('--git-range', base+'..HEAD'))

    def test_git_options_and_invalid_ranges_block(self):
        git, base = self.git_fixture()
        self.body.write_text('second commit\n')
        git('add', 'body.txt'); git('commit', '-qm', 'second')
        # base..HEAD..HEAD has valid endpoints; only the '..' count rejects it (#62).
        for revision in ('--no-patch', 'HEAD', '..HEAD', 'HEAD..', 'HEAD...HEAD', 'HEAD..--no-patch',
                         base+'..HEAD..HEAD'):
            self.blocked(self.invoke('--git-range='+revision), code=2)

    def test_merge_only_content_is_scanned(self):
        git, base = self.git_fixture()
        self.body.write_text('first branch')
        git('add', 'body.txt'); git('commit', '-qm', 'first')
        first = git('rev-parse', 'HEAD').decode().strip()
        git('checkout', '-q', '--detach', base)
        self.body.write_text('second branch')
        git('add', 'body.txt'); git('commit', '-qm', 'second')
        second = git('rev-parse', 'HEAD').decode().strip()
        # Content is introduced only by merge resolution, absent from parents.
        self.body.write_text('fixture-sensitive')
        git('add', 'body.txt')
        tree = git('write-tree').decode().strip()
        merge = git('commit-tree', tree, '-p', first, '-p', second, '-m', 'merge').decode().strip()
        self.body.write_text('public fixture\n')
        self.blocked(self.invoke('--git-range', base+'..'+merge))

    def test_binary_file_and_git_patch_block(self):
        self.body.write_bytes(b'public\x00binary')
        self.blocked(self.invoke())
        self.body.write_text('public fixture\n')
        git, base = self.git_fixture()
        self.body.write_bytes(b'public\x00binary')
        git('add', 'body.txt'); git('commit', '-qm', 'binary')
        self.body.write_text('public fixture\n')
        self.blocked(self.invoke('--git-range', base+'..HEAD'))

    def test_binary_marker_in_text_diff_is_not_a_binary_patch(self):
        git, base = self.git_fixture()
        self.body.write_text('literal Binary files example differ\n')
        git('add', 'body.txt'); git('commit', '-qm', 'ordinary text')
        result = self.invoke('--git-range', base+'..HEAD')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_raw_commit_header_is_scanned(self):
        git, base = self.git_fixture()
        tree = git('rev-parse', 'HEAD^{tree}').decode().strip()
        raw = (f'tree {tree}\nparent {base}\n'
               'author Fixture <fixture@example.invalid> 1700000000 +0000\n'
               'committer Fixture <fixture@example.invalid> 1700000000 +0000\n'
               'x-private fixture-sensitive\n\npublic message\n')
        oid = subprocess.check_output(['git', 'hash-object', '-t', 'commit', '-w', '--stdin'],
            input=raw.encode(), cwd=self.root).decode().strip()
        self.blocked(self.invoke('--git-range', base+'..'+oid))
        # NUL in the message: plain hash-object refuses it (fsck), --literally stores it (#62).
        raw = (f'tree {tree}\nparent {base}\n'
               'author Fixture <fixture@example.invalid> 1700000000 +0000\n'
               'committer Fixture <fixture@example.invalid> 1700000000 +0000\n'
               '\npublic\0message\n')
        oid = subprocess.check_output(['git', 'hash-object', '-t', 'commit', '--literally', '-w', '--stdin'],
            input=raw.encode(), cwd=self.root).decode().strip()
        self.assertIn(b'\0', subprocess.check_output(['git', 'cat-file', 'commit', oid], cwd=self.root))
        self.blocked(self.invoke('--git-range', base+'..'+oid))

    def test_missing_scanner_blocks(self):
        (self.bin/'gitleaks').unlink()
        (self.bin/'git').symlink_to(shutil.which('git'))
        self.env['PATH'] = str(self.bin)
        self.blocked(self.invoke())


HOOK_CASES = Path(__file__).resolve().parent/'fixtures/lint-gate/hook-cases.txt'
ROOT = GATE.parents[2]


class BodyFileTest(PublicationFixture):
    """Issue/PR bodies must be among the scanned --file inputs (Issue #106); textlint no longer runs (Issue #136)."""
    def setUp(self):
        super().setUp()
        (self.bin/'gh').write_text('#!/bin/sh\necho sent > "$GH_MARKER"\n')
        (self.bin/'gh').chmod(0o700)
        # The gate must not install or run textlint.
        for tool in ('npm', 'node', 'npx'):
            (self.bin/tool).write_text('#!/bin/sh\necho called >> "$TOOL_MARKER"\nexit 1\n')
            (self.bin/tool).chmod(0o700)
        self.tools = self.root/'tools-called'
        self.env.update(GH_MARKER=str(self.marker), TOOL_MARKER=str(self.tools))
        self.body.write_text('日本語の本文です。\n')
        self.gh = ['gh', 'issue', 'comment', '5', '--body-file', str(self.body)]

    def test_listed_body_is_published_without_textlint(self):
        # A body that the old lint gate stopped (sentence-length) now publishes.
        self.body.write_text('日本語 BAD の行\n')
        result = self.invoke(command=self.gh)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.tools.exists())

    def test_bodiless_commands(self):
        for command in (['gh', 'label', 'create', 'x'], ['gh', 'pr', 'review', '5', '-c'],
                        ['gh', 'pr', 'comment', '5', '--delete-last', '--yes']):
            with self.subTest(command=command):
                result = self.invoke(command=command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(self.marker.exists())
                self.marker.unlink()

    def test_unreadable_wrapped_or_unlisted_bodies_block(self):
        other = self.root/'other.md'
        other.write_text('日本語\n')
        query = self.root/'q.graphql'
        query.write_text('mutation{x}')
        for command in (['gh', 'issue', 'comment', '5', '-b', 'x'], ['gh', 'issue', 'comment', '5', '-F', '-'],
                        ['gh', 'pr', 'create', '--fill'], ['gh', 'issue', 'new', '-b', 'x'],
                        ['gh', 'issue', 'create', '--title', 't'], ['gh', 'issue', 'comment', '5'],
                        ['gh', 'pr', 'review', '5'], ['gh', 'pr', 'edit', '5'],
                        ['env', '-S', 'gh issue comment 5 -F ' + str(self.body)],
                        ['gh', 'issue', 'comment', '5', '-F', str(other)],
                        ['env', 'gh', 'issue', 'comment', '5', '-F', str(self.body)],
                        ['bash', '-c', 'gh issue comment 5 -F ' + str(self.body)],
                        ['gh', 'api', 'repos/o/r/issues/5/comments', '-f', 'body=x'],
                        ['gh', 'api', 'graphql', '-F', 'query=@' + str(query)],
                        ['gh', 'api', 'graphql', '-f', 'query=# c\nmutation{addComment(input:{}){clientMutationId}}']):
            with self.subTest(command=command):
                result = self.invoke(command=command)
                self.blocked(result, code=3)
                self.assertNotIn('日本語', result.stdout + result.stderr)

    def test_every_body_file_must_be_listed(self):
        other = self.root/'other.md'
        other.write_text('別の本文\n')
        both = ['gh', 'issue', 'comment', '5', '--body-file', str(self.body), '--body-file', str(other)]
        self.blocked(self.invoke(command=both), code=3)
        result = self.invoke('--file', str(other), command=both)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.marker.exists())

    def test_secret_in_listed_body_blocks(self):
        self.body.write_text('fixture-sensitive\n')
        self.blocked(self.invoke(command=self.gh))


class PublishRouteHookTest(unittest.TestCase):
    """Runs the command string registered in .claude/settings.json (Issue #106, D4, D10)."""
    @classmethod
    def setUpClass(cls):
        settings = json.loads((ROOT/'.claude/settings.json').read_text())
        found = [h['command'] for e in settings['hooks']['PreToolUse'] if e.get('matcher') == 'Bash'
                 for h in e['hooks'] if 'publish-route-hook.py' in h['command']]
        assert len(found) == 1, found
        cls.command = found[0]

    def run_hook(self, payload, project=ROOT):
        return subprocess.run(['sh', '-c', self.command], input=payload, text=True, capture_output=True,
                              env=dict(os.environ, CLAUDE_PROJECT_DIR=str(project)), timeout=15, check=False)

    def hook(self, payload, project=ROOT, proc=None):
        proc = proc or self.run_hook(payload, project)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)['hookSpecificOutput']['permissionDecision'] if proc.stdout.strip() else 'allow'

    def test_cases(self):
        cases = []
        for line in HOOK_CASES.read_text().splitlines():
            expected, command = line.split('|', 1)
            command = command.replace('\\n', '\n')
            cases.append((expected, command, json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}})))
        # Each case is its own hook process; run them at once and check in file order (Issue #74).
        with ThreadPoolExecutor(max_workers=8) as pool:
            procs = list(pool.map(self.run_hook, [payload for _, _, payload in cases]))
        for (expected, command, payload), proc in zip(cases, procs):
            with self.subTest(command=command):
                self.assertEqual(self.hook(payload, proc=proc), expected)

    def test_hook_failure_asks(self):
        self.assertEqual(self.hook('not json'), 'ask')
        with tempfile.TemporaryDirectory() as empty:  # the hook script cannot be found or imported
            self.assertEqual(self.hook(json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}}),
                                       project=empty), 'ask')


if __name__ == '__main__':
    unittest.main()
