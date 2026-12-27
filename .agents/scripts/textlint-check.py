#!/usr/bin/env python3
"""Optional textlint check of Japanese text, run by Root only (Issue #127).

Installs the textlint pinned in .agents/tools/textlint into a temporary
directory with `npm ci --ignore-scripts`, checks the given files once with
.agents/config/textlintrc.json and the repository's own rules in
.agents/tools/textlint/rules (Issue #141), prints one line per finding as
`<file>:<line>:<rule> <message>`, and removes the temporary directory.

It runs only from the main worktree with the script, the lockfile, the rules
and the config as committed, so a child's worktree or uncommitted edits cannot change
what the allow rule in .claude/settings.json lets run.

Exit 0 whether or not there are findings (the check is advice and changes no
commit or publication condition), 2 for a missing file, 3 with a reason when
it refuses or cannot check every file.
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT/'.agents/tools/textlint'
TOOL_FILES = ('package.json', 'package-lock.json')
CONFIG = ROOT/'.agents/config/textlintrc.json'
RULES = TOOLS/'rules'
GUARDED = ('.agents/scripts/textlint-check.py', '.agents/config/textlintrc.json',
           *(f'.agents/tools/textlint/{n}' for n in TOOL_FILES), '.agents/tools/textlint/rules')
# Both together stay under Claude Code's default 120 s Bash timeout.
INSTALL_TIMEOUT, LINT_TIMEOUT = 60, 40
# Secrets in the environment never reach npm or textlint; proxies and CA
# settings do, so a corporate network can still fetch the packages.
ENV_KEEP = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY',
            'http_proxy', 'https_proxy', 'no_proxy', 'NODE_EXTRA_CA_CERTS', 'SSL_CERT_FILE',
            'SSL_CERT_DIR')
running = []


def child_env(home=None):
    """Environment for npm ci, or, with home, for textlint (no npm_config_*: it can carry registry tokens)."""
    env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
    if home is not None:
        env['HOME'] = str(home)
        return env
    env.update({k: v for k, v in os.environ.items() if k.startswith('npm_config_')})
    env['npm_config_ignore_scripts'] = 'true'
    return env


def stop_children(signum, frame):
    for proc in running:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    raise SystemExit(3)  # unwinds so the temporary directory is removed


def run_quiet(cmd, cwd, timeout, env):
    """Run cmd with no output in its own session; return its exit code, or None if it could not start or timed out."""
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
    except OSError:
        return None
    running.append(proc)
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        return None
    finally:
        running.remove(proc)


def git(*args):
    return subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True, text=True, check=False)


def guard():
    """Return a refusal reason, or None when the main worktree holds the committed files."""
    git_dir, common = git('rev-parse', '--absolute-git-dir'), git('rev-parse', '--path-format=absolute', '--git-common-dir')
    if git_dir.returncode or common.returncode or git_dir.stdout.strip() != common.stdout.strip():
        return 'not-main-worktree'
    # textlint loads every rule file in the rules directory, so new files count even when
    # untracked files are hidden by config or ignored by an exclude file.
    changed = git('status', '--porcelain', '--untracked-files=all', '--ignored=matching', '--', *GUARDED)
    if changed.returncode or changed.stdout.strip():
        return 'uncommitted-changes'
    return None


def check(files, tmp):
    """Return (finding lines, None) or (None, failure reason)."""
    tools, home = tmp/'tools', tmp/'home'
    tools.mkdir()
    home.mkdir()
    try:
        for name in TOOL_FILES:
            (tools/name).write_bytes((TOOLS/name).read_bytes())
    except OSError:
        return None, 'install-failed'
    # --ignore-scripts: npm ci runs none of the fetched code, so it keeps the real HOME for its cache.
    if run_quiet(['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'], tools, INSTALL_TIMEOUT, child_env()) != 0:
        return None, 'install-failed'
    out = tmp/'result.json'
    names = {str(Path(f).resolve()): f for f in files}
    # Run through node so a noexec temporary directory does not stop it. The fetched
    # code runs here, so it gets an empty HOME instead of the user's dotfiles.
    cmd = ['node', str(tools/'node_modules/textlint/bin/textlint.js'), '--config', str(CONFIG),
           '--rulesdir', str(RULES), '-f', 'json', '-o', str(out), *names]
    if run_quiet(cmd, tools, LINT_TIMEOUT, child_env(home)) is None or not out.exists():
        return None, 'textlint-error'
    try:
        entries = json.loads(out.read_text(encoding='utf-8'))
        if not isinstance(entries, list):
            raise ValueError  # noqa: TRY004 -- handled with the other malformed-output errors below
        lines, seen = [], set()
        for entry in entries:
            path = str(entry['filePath'])
            seen.add(path)
            for m in entry['messages']:
                rule = str(m['ruleId']).rsplit('/', 1)[-1]
                message = ' '.join(str(m.get('message', '')).split())
                lines.append(f"{names.get(path, path)}:{int(m['line'])}:{rule} {message}")
    except (ValueError, KeyError, TypeError):
        return None, 'textlint-error'
    # textlint leaves out files it has no plugin for (.json, no extension, ...).
    skipped = [names[p] for p in names if p not in seen]
    if skipped:
        return None, 'not-checked: ' + ' '.join(skipped)
    return lines, None


def main(argv):
    if not argv or argv[0] in ('-h', '--help'):
        print('usage: textlint-check.py <file>...', file=sys.stderr)
        return 0 if argv else 2
    missing = [f for f in argv if not Path(f).is_file()]
    if missing:
        for f in missing:
            print(f'textlint-check: not a file: {f}', file=sys.stderr)
        return 2
    failure = guard()
    if failure is None:
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, stop_children)
        with tempfile.TemporaryDirectory(prefix='textlint-check-') as tmp:
            lines, failure = check(argv, Path(tmp))
    if failure:
        print(f'textlint-check: {failure}', file=sys.stderr)
        return 3
    for line in lines:
        print(line)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
