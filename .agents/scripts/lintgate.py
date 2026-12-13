"""textlint step of publication-check.py prepare/publish (Issue #106, D1-D3, D6, D7, R3, R4; Issue #105).

textlint comes from the lockfile in <policy root>/.agents/tools/textlint, installed
once per prepare with `npm ci --ignore-scripts`; no package is fetched at lint time.

Body text and textlint output are never printed or stored; only line numbers,
rule names, counts and digests leave this module.
"""
import hashlib
import json
import os
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from pubtext import Blocked, classify

TOOLS = '.agents/tools/textlint'
TOOL_FILES = ('package.json', 'package-lock.json')
CONFIG = '.agents/config/textlintrc.json'
SKIP_REASONS = ('install-failed', 'textlint-error')
FAILURE_TTL = 600
TIMEOUT = 100  # seconds, for npm ci and for each textlint run
# GitHub tokens and other secrets never reach the fetched code; proxies and CA
# settings do, so a corporate network can still fetch the packages.
ENV_KEEP = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY',
            'http_proxy', 'https_proxy', 'no_proxy', 'NODE_EXTRA_CA_CERTS', 'SSL_CERT_FILE',
            'SSL_CERT_DIR')
LINE_BREAK = re.compile(r'\r\n|\r|\n')  # textlint's own line split, not str.splitlines()
CHECKBOX = re.compile(r'^(\s*[-*+]\s+)\[[ xX]\]')


class LintBlocked(Exception):
    """Fixed-text refusal from the lint gate (never contains body text)."""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def lines_of(data):
    return LINE_BREAK.split(data.decode('utf-8'))


def english_only(line):
    return all(ord(ch) < 0x80 for ch in line)


def normalise(line):
    return CHECKBOX.sub(r'\1[ ]', line)


def lint_env():
    env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
    env.update({k: v for k, v in os.environ.items() if k.startswith('npm_config_')})
    env['npm_config_ignore_scripts'] = 'true'
    return env


def run_quiet(cmd, cwd):
    """Run cmd with no output in its own session; return its exit code, or None if it could not start or timed out."""
    try:
        # Output is discarded (pipes could keep a grandchild alive past the
        # timeout) and the run gets its own session so the whole group stops.
        proc = subprocess.Popen(cmd, cwd=cwd, env=lint_env(), stdin=subprocess.DEVNULL,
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


def install_textlint(policy_root, tools):
    """Copy the pinned manifest into tools and run npm ci there; return a failure reason or None."""
    for name in TOOL_FILES:
        try:
            (tools/name).write_bytes((policy_root/TOOLS/name).read_bytes())
        except OSError:
            return 'install-failed'
    if run_quiet(['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'], tools) != 0:
        return 'install-failed'
    return None


def run_textlint(data, tools, config):
    """Return (findings, failure); failure is one of SKIP_REASONS or None. tools holds the install from install_textlint."""
    with tempfile.TemporaryDirectory(prefix='publication-lint-') as tmp:
        copy, out = Path(tmp)/'body.md', Path(tmp)/'result.json'
        copy.write_bytes(data)
        # Run through node so a noexec temporary directory does not stop it.
        cmd = ['node', str(tools/'node_modules/textlint/bin/textlint.js'), '--config', str(config), '-f', 'json', '-o', str(out), str(copy)]
        # textlint's exit code is not used: a missing result is the failure, as before.
        if run_quiet(cmd, tools) is None or not out.exists():
            return None, 'install-failed'
        try:
            entries = json.loads(out.read_text(encoding='utf-8'))
            if not isinstance(entries, list):
                raise ValueError  # noqa: TRY004 -- handled with the other malformed-output errors below
            return [(int(m['line']), str(m['ruleId']).rsplit('/', 1)[-1])
                    for e in entries for m in e['messages']], None
        except (ValueError, KeyError, TypeError):
            return None, 'textlint-error'


def failures(state):
    path = state/'lint-failures.json'
    try:
        records = json.loads(path.read_text())
    except (OSError, ValueError):
        records = {}
    return path, records if isinstance(records, dict) else {}


def remember_failure(state, digest, reason):
    path, records = failures(state)
    now = time.time()
    records = {k: v for k, v in records.items() if now - v.get('at', 0) < FAILURE_TTL}
    records[digest] = {'reason': reason, 'at': now}
    path.write_text(json.dumps(records))


def observed_failure(state, digest, reason):
    record = failures(state)[1].get(digest)
    return (isinstance(record, dict) and record.get('reason') == reason and
            time.time() - record.get('at', 0) < FAILURE_TTL)


def bodies(command, inputs):
    """Body bytes taken from the snapshot, or None when the command carries no body."""
    try:
        files = classify(command)
    except Blocked as error:
        raise LintBlocked(str(error))
    if files is None:
        return None
    datas = []
    for name in files:
        resolved = str(Path(name).resolve())
        if resolved not in inputs:
            raise LintBlocked('body file is not among --file inputs; pass it with --file')
        datas.append(inputs[resolved])
    return datas


def check(args, command, inputs, state):
    """Run after the secret scan and --context-reviewed; return the receipt's lint record."""
    datas = bodies(command, inputs)
    if datas is None:
        if args.lint_skip or args.lint_reviewed or args.lint_base:
            raise LintBlocked('lint options given for a command without a body')
        return {'mode': 'not-required'}
    digest = sha(b'\0'.join(datas))
    if args.lint_skip:
        if args.lint_skip not in SKIP_REASONS or not observed_failure(state, digest, args.lint_skip):
            raise LintBlocked('--lint-skip is accepted only after prepare observed that failure '
                              'for this body within 10 minutes')
        return {'mode': 'skip', 'reason': args.lint_skip, 'body_sha256': digest}
    base, base_sha = set(), None
    if args.lint_base:
        raw = Path(args.lint_base).read_bytes()
        base, base_sha = {normalise(line) for line in lines_of(raw)}, sha(raw)
        if raw in datas:
            raise LintBlocked('--lint-base must be the previous body, not the body being published')
    config = Path(args.policy_root)/CONFIG
    findings, suppressed = [], 0
    # One npm ci per call; every body is linted with the same install.
    with tempfile.TemporaryDirectory(prefix='publication-lint-tools-') as tools:
        failure = install_textlint(Path(args.policy_root), Path(tools))
        for data in ([] if failure else datas):
            result, failure = run_textlint(data, Path(tools), config)
            if failure:
                break
            lines = lines_of(data)
            for line, rule in result:
                text = lines[line-1] if 0 < line <= len(lines) else ''
                if rule == 'ai-tech-writing-guideline' or english_only(text):
                    continue
                if normalise(text) in base:
                    suppressed += 1
                    continue
                findings.append(f'{line}:{rule}')
    if failure:
        remember_failure(state, digest, failure)
        raise LintBlocked(f'textlint did not run ({failure}); fix the cause and retry, or '
                          f'retry with --lint-skip {failure}')
    record = {'mode': 'checked', 'findings': len(findings), 'base_suppressed': suppressed,
              'body_sha256': digest, 'lint_base_sha256': base_sha}
    if not findings:
        return record
    token = sha(('\n'.join(findings) + digest).encode())[:8]
    if args.lint_reviewed != token:
        raise LintBlocked('textlint findings: ' + ', '.join(findings) +
                          '. Handle them per ai-writing-lint "指摘の扱い", fix the body and '
                          f'prepare again, or pass --lint-reviewed {token} for findings kept on purpose')
    record['reviewed'] = token
    return record


def verify(record, command, inputs):
    """publish: the receipt must carry a lint record matching the body being sent."""
    datas = bodies(command, inputs)
    if datas is None:
        return record == {'mode': 'not-required'}
    if not isinstance(record, dict) or record.get('body_sha256') != sha(b'\0'.join(datas)):
        return False
    if record.get('mode') == 'skip':
        return record.get('reason') in SKIP_REASONS
    findings = record.get('findings')
    return (record.get('mode') == 'checked' and isinstance(findings, int) and
            (findings == 0 or isinstance(record.get('reviewed'), str)))
