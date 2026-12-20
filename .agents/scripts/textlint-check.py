#!/usr/bin/env python3
"""Optional textlint check of Japanese text, run by Root only (Issue #127).

Installs the textlint pinned in .agents/tools/textlint into a temporary
directory with `npm ci --ignore-scripts`, checks the given files once with
.agents/config/textlintrc.json, prints one line per finding as
`<file>:<line>:<rule> <message>`, and removes the temporary directory.

Exit 0 whether or not there are findings (the check is advice and changes no
commit or publication condition), 2 for a missing file, 3 when textlint could
not be installed or its result could not be read.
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
TIMEOUT = 100  # seconds, for npm ci and for the textlint run
# GitHub tokens and other secrets never reach the fetched code; proxies and CA
# settings do, so a corporate network can still fetch the packages.
ENV_KEEP = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY',
            'http_proxy', 'https_proxy', 'no_proxy', 'NODE_EXTRA_CA_CERTS', 'SSL_CERT_FILE',
            'SSL_CERT_DIR')


def child_env():
    env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
    env.update({k: v for k, v in os.environ.items() if k.startswith('npm_config_')})
    env['npm_config_ignore_scripts'] = 'true'
    return env


def run_quiet(cmd, cwd):
    """Run cmd with no output in its own session; return its exit code, or None if it could not start or timed out."""
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, env=child_env(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
    except OSError:
        return None
    try:
        return proc.wait(timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        return None


def check(files, tmp):
    """Return (finding lines, None) or (None, failure reason)."""
    tools = tmp/'tools'
    tools.mkdir()
    try:
        for name in TOOL_FILES:
            (tools/name).write_bytes((TOOLS/name).read_bytes())
    except OSError:
        return None, 'install-failed'
    if run_quiet(['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'], tools) != 0:
        return None, 'install-failed'
    out = tmp/'result.json'
    names = {str(Path(f).resolve()): f for f in files}
    # Run through node so a noexec temporary directory does not stop it; textlint's
    # exit code is not used (findings make it 1), a missing result is the failure.
    cmd = ['node', str(tools/'node_modules/textlint/bin/textlint.js'), '--config', str(CONFIG),
           '-f', 'json', '-o', str(out), *names]
    if run_quiet(cmd, tools) is None or not out.exists():
        return None, 'install-failed'
    try:
        entries = json.loads(out.read_text(encoding='utf-8'))
        if not isinstance(entries, list):
            raise ValueError  # noqa: TRY004 -- handled with the other malformed-output errors below
        lines = []
        for entry in entries:
            name = names.get(str(entry['filePath']), str(entry['filePath']))
            for m in entry['messages']:
                rule = str(m['ruleId']).rsplit('/', 1)[-1]
                message = ' '.join(str(m.get('message', '')).split())
                lines.append(f"{name}:{int(m['line'])}:{rule} {message}")
        return lines, None
    except (ValueError, KeyError, TypeError):
        return None, 'textlint-error'


def main(argv):
    if not argv or argv[0] in ('-h', '--help'):
        print('usage: textlint-check.py <file>...', file=sys.stderr)
        return 0 if argv else 2
    missing = [f for f in argv if not Path(f).is_file()]
    if missing:
        for f in missing:
            print(f'textlint-check: not a file: {f}', file=sys.stderr)
        return 2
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
