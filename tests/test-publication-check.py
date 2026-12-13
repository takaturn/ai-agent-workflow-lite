#!/usr/bin/env python3
"""Model-free publication gate tests; all dispatches are local fixture commands."""
import hashlib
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
POLICY = GATE.parents[1]/'config/publication-policy.json'


class PolicyRoot:
    """A plain repository with the real protected path list; no approval state (#85)."""
    def __init__(self, test):
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()/'work'
        subprocess.run(['git', 'init', '-q', str(self.work)], check=True)
        (self.work/'.agents/config').mkdir(parents=True)
        (self.work/'.agents/config/publication-policy.json').write_bytes(POLICY.read_bytes())
        (self.work/'AGENTS.md').write_text('Fixture rules\n')
        self.commit_all('policy')

    def commit_all(self, message):
        for args in (['add', '.'], ['commit', '-qm', message]):
            subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                            *args], cwd=self.work, check=True)


class PublicationFixture(unittest.TestCase):
    """Shared setup only; holding no tests, it runs no case twice (Issue #74)."""
    def setUp(self):
        self.policy = PolicyRoot(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root/'bin'
        self.bin.mkdir()
        scanner = self.bin/'gitleaks'
        scanner.write_text('#!/usr/bin/env python3\nimport os,sys\ndata=sys.stdin.buffer.read()\nif os.environ.get("SCAN_CHANGES"): open(os.environ["SCAN_CHANGES"],"w").write("Changed during scan\\n")\nprint("scanner diagnostic must stay private")\nsys.exit(int(os.environ.get("SCAN_EXIT", "0")) or (1 if b"fixture-sensitive" in data else 0))\n')
        scanner.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.bin)+os.pathsep+os.environ['PATH'],
                        XDG_STATE_HOME=str(self.root/'state'))
        self.body = self.root/'body.txt'
        self.body.write_text('public fixture\n')
        self.marker = self.root/'published'
        self.command = [sys.executable, '-c', 'from pathlib import Path; import sys; Path(sys.argv[1]).write_text("sent")', str(self.marker)]

    def invoke(self, mode, *extra, command=None):
        return subprocess.run([sys.executable, str(GATE), mode, '--policy-root', str(self.policy.work), '--target', 'fixture:local',
            '--file', str(self.body), *extra, '--', *(command or self.command)],
            env=self.env, cwd=self.root, capture_output=True, text=True, check=False)

    def prepare(self):
        result = self.invoke('prepare', '--context-reviewed')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('diagnostic', result.stdout+result.stderr)
        return result.stdout.strip()


class PublicationTest(PublicationFixture):
    def test_protected_change_after_prepare_blocks_dispatch(self):
        receipt = self.prepare()
        (self.policy.work/'AGENTS.md').write_text('Changed after prepare\n')
        self.assertNotEqual(self.invoke('publish','--receipt',receipt).returncode,0)
        self.assertFalse(self.marker.exists())
        self.policy.commit_all('a commit does not restore the snapshot')
        self.assertNotEqual(self.invoke('publish','--receipt',receipt).returncode,0)
        self.assertFalse(self.marker.exists())
        # No local approval exists: a fresh prepare of the changed policy publishes.
        new_receipt=self.prepare()
        self.assertEqual(self.invoke('publish','--receipt',new_receipt).returncode,0)
        # The scanner changes the policy synchronously during the publish scan,
        # so only the re-check just before dispatch can block it (#62).
        self.marker.unlink()
        last_receipt=self.prepare()
        self.env['SCAN_CHANGES']=str(self.policy.work/'AGENTS.md')
        self.assertNotEqual(self.invoke('publish','--receipt',last_receipt).returncode,0)
        self.assertEqual((self.policy.work/'AGENTS.md').read_text(),'Changed during scan\n')
        self.assertFalse(self.marker.exists())

    def test_policy_root_must_be_a_worktree_root(self):
        # A subdirectory with its own policy copy is still not a policy root.
        nested = self.policy.work/'nested/.agents/config'
        nested.mkdir(parents=True)
        (nested/'publication-policy.json').write_bytes(POLICY.read_bytes())
        for root in (self.policy.work/'nested', self.policy.work.parent, 'list-policy'):
            if root == 'list-policy':
                (self.policy.work/'.agents/config/publication-policy.json').write_text('[]')
                root = self.policy.work
            result = subprocess.run([sys.executable, str(GATE), 'prepare', '--policy-root', str(root),
                '--target', 'fixture:local', '--file', str(self.body), '--context-reviewed', '--', *self.command],
                env=self.env, cwd=self.root, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 2, root)
            self.assertIn('publication blocked', result.stderr)

    def test_help_before_separator(self):
        # A new case: help is unrelated to the existing cases' fixtures (tests/README.md rule 2).
        # Any -h/--help before -- prints usage and exits 0, even as an option value; nothing is checked or sent.
        for args in (['--help'], ['prepare', '-h'], ['prepare', '--target', '-h']):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, str(GATE), *args], env=self.env, cwd=self.root,
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 0)
                for text in ('follows --', '--receipt', 'python3 .agents/scripts/publication-check.py prepare'):
                    self.assertIn(text, result.stdout)
        # Help before -- also wins over a full call: no receipt is written and the command is not run.
        for mode, extra in (('prepare', ['--context-reviewed', '-h']), ('publish', ['--receipt', '-h'])):
            with self.subTest(mode=mode):
                result = self.invoke(mode, *extra)
                self.assertEqual(result.returncode, 0)
                self.assertIn('follows --', result.stdout)
                self.assertEqual(result.stderr, '')
                self.assertFalse(self.marker.exists())
                self.assertEqual(list((self.root/'state').rglob('receipt-*.json')), [])
        # Without -- and without help the existing error stays.
        result = subprocess.run([sys.executable, str(GATE), 'prepare', '--policy-root', str(self.policy.work),
            '--target', 'fixture:local', '--file', str(self.body), '--context-reviewed'],
            env=self.env, cwd=self.root, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn('separate publication command with --', result.stderr)
        # After -- a --help belongs to the publication command, which receives it.
        command = [sys.executable, '-c', 'from pathlib import Path; import sys; Path(sys.argv[1]).write_text(" ".join(sys.argv[2:]))',
                   str(self.marker), '--help', '-h']
        prepared = self.invoke('prepare', '--context-reviewed', command=command)
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        self.assertNotIn('follows --', prepared.stdout)
        published = self.invoke('publish', '--receipt', prepared.stdout.strip(), command=command)
        self.assertEqual(published.returncode, 0, published.stderr)
        self.assertEqual(self.marker.read_text(), '--help -h')

    def test_unreviewed_and_missing_receipt_block(self):
        self.assertNotEqual(self.invoke('prepare').returncode, 0)
        self.assertNotEqual(self.invoke('publish').returncode, 0)
        self.assertFalse(self.marker.exists())

    def test_success_consumed_before_retry(self):
        receipt = self.prepare()
        self.assertEqual(self.invoke('publish', '--receipt', receipt).returncode, 0)
        self.assertTrue(self.marker.exists())
        self.marker.unlink()
        self.assertNotEqual(self.invoke('publish', '--receipt', receipt).returncode, 0)
        self.assertFalse(self.marker.exists())

    def test_changed_body_or_command_blocks(self):
        receipt = self.prepare()
        self.body.write_text('changed body')
        self.assertNotEqual(self.invoke('publish', '--receipt', receipt).returncode, 0)
        self.body.write_text('public fixture\n')
        self.assertNotEqual(self.invoke('publish', '--receipt', receipt, command=self.command+['changed']).returncode, 0)
        self.assertFalse(self.marker.exists())

    def test_detection_and_scanner_failure_block_without_output(self):
        self.body.write_text('fixture-sensitive')
        result = self.invoke('prepare', '--context-reviewed')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('fixture-sensitive', result.stdout+result.stderr)
        self.body.write_text('public fixture\n')
        receipt = self.prepare()
        for code in ('1', '2', '127'):
            self.env['SCAN_EXIT'] = code
            result = self.invoke('publish', '--receipt', receipt)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('diagnostic', result.stdout+result.stderr)
            self.assertFalse(self.marker.exists())

    def test_transient_secret_and_commit_message_in_range(self):
        subprocess.run(['git','init','-q',str(self.root)],check=True)
        def git(*args):
            return subprocess.check_output(['git','-c','user.name=Fixture','-c','user.email=fixture@example.invalid',*args],cwd=self.root)
        git('add','body.txt');git('commit','-qm','base')
        base=git('rev-parse','HEAD').decode().strip()
        self.body.write_text('fixture-sensitive');git('add','body.txt');git('commit','-qm','temporary')
        self.body.write_text('public fixture\n');git('add','body.txt');git('commit','-qm','removed')
        # State home is now under a Git repo: use an external fixture directory.
        with tempfile.TemporaryDirectory() as external:
            self.env['XDG_STATE_HOME']=external
            result=self.invoke('prepare','--context-reviewed','--git-range',base+'..HEAD')
            self.assertNotEqual(result.returncode,0)
            self.assertFalse(self.marker.exists())
        # A new non-existent state directory inside Git must also be refused.
        self.env["XDG_STATE_HOME"] = str(self.root/"new-state")
        self.assertNotEqual(self.invoke('prepare','--context-reviewed').returncode,0)

    def git_fixture(self):
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        def git(*args):
            return subprocess.check_output(['git', '-c', 'user.name=Fixture', '-c',
                'user.email=fixture@example.invalid', *args], cwd=self.root)
        git('add', 'body.txt'); git('commit', '-qm', 'base')
        return git, git('rev-parse', 'HEAD').decode().strip()

    def test_git_options_and_invalid_ranges_block(self):
        git, base = self.git_fixture()
        self.body.write_text('second commit\n')
        git('add', 'body.txt'); git('commit', '-qm', 'second')
        with tempfile.TemporaryDirectory() as state:
            self.env['XDG_STATE_HOME'] = state
            # base..HEAD..HEAD has valid endpoints; only the '..' count rejects it (#62).
            for revision in ('--no-patch', 'HEAD', '..HEAD', 'HEAD..', 'HEAD...HEAD', 'HEAD..--no-patch',
                             base+'..HEAD..HEAD'):
                result = self.invoke('prepare', '--context-reviewed', '--git-range='+revision)
                self.assertNotEqual(result.returncode, 0, revision)
            self.assertFalse(self.marker.exists())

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
        with tempfile.TemporaryDirectory() as state:
            self.env['XDG_STATE_HOME'] = state
            result = self.invoke('prepare', '--context-reviewed', '--git-range', base+'..'+merge)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.marker.exists())

    def test_binary_file_and_git_patch_block(self):
        self.body.write_bytes(b'public\x00binary')
        self.assertNotEqual(self.invoke('prepare', '--context-reviewed').returncode, 0)
        self.body.write_text('public fixture\n')
        git, base = self.git_fixture()
        self.body.write_bytes(b'public\x00binary')
        git('add', 'body.txt'); git('commit', '-qm', 'binary')
        self.body.write_text('public fixture\n')
        with tempfile.TemporaryDirectory() as state:
            self.env['XDG_STATE_HOME'] = state
            result = self.invoke('prepare', '--context-reviewed', '--git-range', base+'..HEAD')
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.marker.exists())

    def test_binary_marker_in_text_diff_is_not_a_binary_patch(self):
        git, base = self.git_fixture()
        self.body.write_text('literal Binary files example differ\n')
        git('add', 'body.txt'); git('commit', '-qm', 'ordinary text')
        with tempfile.TemporaryDirectory() as state:
            self.env['XDG_STATE_HOME'] = state
            result = self.invoke('prepare', '--context-reviewed', '--git-range', base+'..HEAD')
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
        with tempfile.TemporaryDirectory() as state:
            self.env['XDG_STATE_HOME'] = state
            result = self.invoke('prepare', '--context-reviewed', '--git-range', base+'..'+oid)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('publication blocked', result.stderr)
            self.assertFalse(self.marker.exists())
        # NUL in the message: plain hash-object refuses it (fsck), --literally stores it (#62).
        raw = (f'tree {tree}\nparent {base}\n'
               'author Fixture <fixture@example.invalid> 1700000000 +0000\n'
               'committer Fixture <fixture@example.invalid> 1700000000 +0000\n'
               '\npublic\0message\n')
        oid = subprocess.check_output(['git', 'hash-object', '-t', 'commit', '--literally', '-w', '--stdin'],
            input=raw.encode(), cwd=self.root).decode().strip()
        self.assertIn(b'\0', subprocess.check_output(['git', 'cat-file', 'commit', oid], cwd=self.root))
        with tempfile.TemporaryDirectory() as state:
            self.env['XDG_STATE_HOME'] = state
            result = self.invoke('prepare', '--context-reviewed', '--git-range', base+'..'+oid)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.marker.exists())

    def test_missing_scanner_blocks(self):
        (self.bin/'gitleaks').unlink()
        (self.bin/'git').symlink_to(shutil.which('git'))
        self.env['PATH'] = str(self.bin)
        self.assertNotEqual(self.invoke('prepare', '--context-reviewed').returncode, 0)
        self.assertFalse(self.marker.exists())


FAKE_NPM = Path(__file__).resolve().parent/'fixtures/lint-gate/fake-npm'
HOOK_CASES = Path(__file__).resolve().parent/'fixtures/lint-gate/hook-cases.txt'
ROOT = GATE.parents[2]


class LintGateTest(PublicationFixture):
    """prepare runs textlint on Issue/PR bodies (Issue #106); npm and gh are local fakes."""
    def setUp(self):
        super().setUp()
        shutil.copy(FAKE_NPM, self.bin/'npm')
        (self.bin/'npm').chmod(0o700)
        (self.bin/'node').write_text('#!/bin/sh\nexec python3 "$@"\n')
        (self.bin/'node').chmod(0o700)
        (self.bin/'gh').write_text('#!/bin/sh\necho sent > "$GH_MARKER"\n')
        (self.bin/'gh').chmod(0o700)
        self.env.update(GH_MARKER=str(self.marker), GH_TOKEN='fixture-token', HTTPS_PROXY='http://proxy.invalid')
        (self.policy.work/'.agents/config/textlintrc.json').write_text('{}\n')
        tools = self.policy.work/'.agents/tools/textlint'
        tools.mkdir(parents=True)
        (tools/'package.json').write_text('{}\n')
        (tools/'package-lock.json').write_text('{"lockfileVersion": 3}\n')
        self.body.write_text('日本語の本文です。\n')
        self.gh = ['gh', 'issue', 'comment', '5', '--body-file', str(self.body)]

    def mode(self, value):
        (self.bin/'fake-mode').write_text(value)

    def lint(self, *extra, command=None):
        return self.invoke('prepare', '--context-reviewed', *extra, command=command or self.gh)

    def receipt(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        path = result.stdout.strip()
        return path, json.loads(Path(path).read_text())['lint']

    def test_japanese_body_is_linted_before_publish(self):
        # red before #106: prepare passed a Japanese body without any lint.
        self.body.write_text('日本語 BAD の行\nBAD english only line\n日本語 GUIDE\n')
        result = self.lint()
        self.assertEqual(result.returncode, 3)
        self.assertIn('1:sentence-length', result.stderr)
        self.assertNotIn('2:', result.stderr)  # English-only line
        self.assertNotIn('guideline', result.stderr)
        self.assertNotIn('日本語', result.stderr+result.stdout)
        token = result.stderr.split('--lint-reviewed ')[1][:8]
        self.assertNotEqual(self.lint('--lint-reviewed', '00000000').returncode, 0)
        path, lint = self.receipt(self.lint('--lint-reviewed', token))
        self.assertEqual((lint['mode'], lint['findings'], lint['reviewed']), ('checked', 1, token))
        for record in ('fake-env', 'fake-npm-env'):  # textlint and npm ci, which fetches
            env = json.loads((self.bin/record).read_text())
            self.assertNotIn('GH_TOKEN', env)
            self.assertIn('HTTPS_PROXY', env)
        self.assertEqual(self.invoke('publish', '--receipt', path, command=self.gh).returncode, 0)
        self.assertTrue(self.marker.exists())

    def test_clean_body_and_bodiless_commands(self):
        _path, lint = self.receipt(self.lint())
        self.assertEqual((lint['mode'], lint['findings']), ('checked', 0))
        resolve = ['gh', 'api', 'graphql', '-f', ('query=\n  mutation($id: ID!) {\n    resolveReviewThread('
                   'input: {threadId: $id}) {\n      thread { id isResolved }\n    }\n  }'), '-f', 'id=PRRT_x']
        for command in (['gh', 'label', 'create', 'x'], resolve, ['gh', 'pr', 'review', '5', '-c'],
                        ['git', 'push', 'gh', 'HEAD:x'], ['gh', 'pr', 'comment', '5', '--delete-last', '--yes']):
            self.assertEqual(self.receipt(self.lint(command=command))[1], {'mode': 'not-required'}, command)
        # With npm and gh on PATH, a bodiless command still prepares and publishes (Issue #74:
        # this was checked only by PublicationTest's cases rerun here through inheritance).
        receipt = self.prepare()
        self.assertEqual(self.invoke('publish', '--receipt', receipt).returncode, 0)
        self.assertEqual(self.marker.read_text(), 'sent')
        self.assertEqual(self.lint('--lint-skip', 'install-failed', command=['gh', 'label', 'create', 'x']).returncode, 3)

    def test_unreadable_or_wrapped_bodies_block(self):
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
            result = self.lint(command=command)
            self.assertEqual(result.returncode, 3, command)
        self.assertFalse((self.bin/'fake-calls').exists())  # refused before textlint runs
        self.assertFalse((self.bin/'fake-npm-calls').exists())  # and before npm ci runs
        self.assertFalse(self.marker.exists())

    def test_missing_lockfile_is_install_failed(self):
        (self.policy.work/'.agents/tools/textlint/package-lock.json').unlink()
        result = self.lint()
        self.assertEqual(result.returncode, 3)
        self.assertIn('install-failed', result.stderr)
        self.assertFalse((self.bin/'fake-npm-calls').exists())  # npm ci needs the lockfile copied first
        self.assertFalse((self.bin/'fake-calls').exists())
        self.assertFalse(self.marker.exists())

    def test_one_npm_ci_for_every_body_in_a_prepare(self):
        other = self.root/'other.md'
        other.write_text('別の本文です。\n')
        command = ['gh', 'issue', 'comment', '5', '--body-file', str(self.body), '--body-file', str(other)]
        result = self.invoke('prepare', '--context-reviewed', '--file', str(other), command=command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.bin/'fake-npm-calls').read_text().splitlines(),
                         ['ci --ignore-scripts --no-audit --no-fund'])
        self.assertEqual(len((self.bin/'fake-calls').read_text().splitlines()), 2)  # one textlint run per body
        self.assertEqual(json.loads(Path(result.stdout.strip()).read_text())['lint']['mode'], 'checked')

    def test_failures_allow_only_an_observed_skip(self):
        self.assertEqual(self.lint('--lint-skip', 'install-failed').returncode, 3)  # not observed yet
        for mode, reason in (('npmfail', 'install-failed'), ('badjson', 'textlint-error')):
            self.mode(mode)
            result = self.lint()
            self.assertEqual(result.returncode, 3, mode)
            self.assertIn(reason, result.stderr)
            other = 'install-failed' if reason == 'textlint-error' else 'textlint-error'
            self.assertEqual(self.lint('--lint-skip', other).returncode, 3)
            self.assertEqual(self.lint('--lint-skip', 'not-approved').returncode, 3)
            self.assertEqual(self.receipt(self.lint('--lint-skip', reason))[1]['reason'], reason)
        self.assertEqual(self.lint('--lint-skip', 'npx-failed').returncode, 3)  # the old name is not accepted
        self.body.write_text('別の本文です。\n')
        self.assertEqual(self.lint('--lint-skip', 'textlint-error').returncode, 3)

    def test_base_suppression_is_counted(self):
        base = self.root/'base.md'
        base.write_text('- [ ] 日本語 BAD\n')
        self.body.write_text('- [x] 日本語 BAD\n日本語\n')
        lint = self.receipt(self.lint('--lint-base', str(base)))[1]
        self.assertEqual((lint['findings'], lint['base_suppressed']), (0, 1))
        self.assertEqual(lint['lint_base_sha256'], hashlib.sha256(base.read_bytes()).hexdigest())
        self.assertEqual(self.lint('--lint-base', str(self.body)).returncode, 3)  # the body itself is no base

    def test_lines_split_like_textlint(self):
        # str.splitlines() would split at U+2028 and drop line 1 as English-only.
        self.body.write_text('BAD ascii 日本語\r日本語\n')
        result = self.lint()
        self.assertEqual(result.returncode, 3)
        self.assertIn('1:sentence-length', result.stderr)

    def test_publish_rechecks_the_lint_record(self):
        path, _ = self.receipt(self.lint())
        record = json.loads(Path(path).read_text())
        for lint in ({'mode': 'not-required'}, dict(record['lint'], findings=1)):
            record['lint'] = lint
            Path(path).write_text(json.dumps(record))
            self.assertNotEqual(self.invoke('publish', '--receipt', path, command=self.gh).returncode, 0)
        self.assertFalse(self.marker.exists())

    def test_fake_npm_runs_from_any_directory(self):
        elsewhere = Path(self.tmp.name)/'elsewhere'
        elsewhere.mkdir()
        shutil.copy(FAKE_NPM, elsewhere/'npm')
        (elsewhere/'npm').chmod(0o700)
        (elsewhere/'fake-mode').write_text('npmfail')
        self.env['PATH'] = str(elsewhere) + os.pathsep + self.env['PATH']
        self.assertIn('install-failed', self.lint().stderr)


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
