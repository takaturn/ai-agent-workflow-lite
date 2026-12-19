#!/usr/bin/env python3
"""Cooperative publication gate: scan the inputs, then run the command once (Issue #138).

Raw CLI calls bypass this wrapper.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pubtext import Blocked, classify


def digest(data):
    return hashlib.sha256(data).hexdigest()


def body_record(command, inputs):
    """Bind the body files of a gh write to the scanned --file inputs (Issue #106).

    textlint no longer runs here (Issue #136); the binding stays so that every
    published body is a file that went through the secret scan.
    """
    files = classify(command)
    if files is None:
        return {'mode': 'not-required'}
    datas = []
    for name in files:
        resolved = str(Path(name).resolve())
        if resolved not in inputs:
            raise Blocked('body file is not among --file inputs; pass it with --file')
        datas.append(inputs[resolved])
    return {'mode': 'body', 'body_sha256': digest(b'\0'.join(datas))}


def snapshot(args):
    files = []
    payloads = []
    for raw in args.file:
        path = Path(raw).resolve(strict=True)
        data = path.read_bytes()
        # Rich/binary artifacts require a separate content-review workflow.
        if b'\x00' in data:
            raise ValueError('binary publication input unsupported')
        data.decode('utf-8')
        files.append({'path': str(path), 'sha256': digest(data)})
        payloads.append(data)
    revision = None
    if args.git_range:
        # Include each outgoing commit (including subsequently removed content),
        # commit messages and file modes, not only the final tree diff.
        if args.git_range.startswith('-') or args.git_range.count('..') != 1 or '...' in args.git_range:
            raise ValueError('explicit base..head range required')
        endpoints = args.git_range.split('..')
        if any(not endpoint or endpoint.startswith('-') for endpoint in endpoints):
            raise ValueError('two revision endpoints required')
        git_env = dict(os.environ, GIT_NO_REPLACE_OBJECTS='1', GIT_GRAFT_FILE=os.devnull)
        commits = [subprocess.check_output(['git', 'rev-parse', '--verify',
                    '--end-of-options', endpoint+'^{commit}'], stderr=subprocess.PIPE, env=git_env)
                    .decode('ascii').strip() for endpoint in endpoints]
        resolved_range = commits[0]+'..'+commits[1]
        data = subprocess.check_output(['git', '-c', 'color.ui=false', '-c', 'core.quotePath=true', 'log',
            '--no-ext-diff', '--no-textconv', '--format=fuller', '--binary', '-p',
            '--diff-merges=first-parent', '--no-renames', resolved_range, '--'],
            stderr=subprocess.PIPE, env=git_env)
        raw_objects = []
        outgoing = subprocess.check_output(['git', 'rev-list', resolved_range, '--'],
                                          stderr=subprocess.PIPE, env=git_env)
        for oid in outgoing.decode('ascii').splitlines():
            raw = subprocess.check_output(['git', 'cat-file', 'commit', oid],
                                          stderr=subprocess.PIPE, env=git_env)
            raw.decode('utf-8')
            if b'\x00' in raw:
                raise ValueError('binary commit metadata unsupported')
            raw_objects.append({'oid': oid, 'sha256': digest(raw)})
            payloads.append(raw)
        if any(line == b'GIT binary patch' or
               (line.startswith(b'Binary files ') and line.endswith(b' differ'))
               for line in data.splitlines()):
            raise ValueError('binary Git patch unsupported; publication blocked')
        if not data:
            raise ValueError('empty Git range')
        data.decode('utf-8')
        revision = {'range': args.git_range, 'resolved_range': resolved_range, 'sha256': digest(data),
                    'raw_commits': raw_objects}
        payloads.append(data)
    command = args.command
    if command and command[0] == '--':
        command = command[1:]
    if not command or not payloads:
        raise ValueError('explicit command and publication inputs required')
    payloads.append(json.dumps(command, ensure_ascii=False).encode())
    return {'files': files, 'git': revision, 'command_sha256': digest(payloads[-1])}, payloads, command


def scan(payloads):
    env = {k: v for k, v in os.environ.items()
           if k not in ('GITLEAKS_CONFIG', 'GITLEAKS_CONFIG_TOML')}
    # Use a clean cwd and built-in rules; neither repo config nor allow comments
    # may suppress a finding. Scanner output is never printed or persisted.
    with tempfile.TemporaryDirectory(prefix='publication-scan-') as tmp:
        for payload in payloads:
            result = subprocess.run(['gitleaks', 'stdin', '--no-banner', '--redact=100',
                '--ignore-gitleaks-allow', '--gitleaks-ignore-path', tmp+'/no-ignore',
                '--timeout', '30'], input=payload, capture_output=True, cwd=tmp, env=env,
                timeout=35, check=False)
            if result.returncode != 0:
                raise ValueError('secret scan detected a candidate or failed; publication blocked')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='The publication command follows --. Pass every body file with --file, for example:\n'
               '  python3 .agents/scripts/publication-check.py --file body.md -- \\\n'
               '    gh pr create --title <title> --body-file body.md\n'
               'For a push, pass --git-range <remote-base>..HEAD.')
    parser.add_argument('--file', action='append', default=[])
    parser.add_argument('--git-range', help='all outgoing commits, e.g. origin/main..HEAD')
    # Separate command explicitly, so gate options cannot be confused with CLI args.
    argv = sys.argv[1:]
    # Help only before --: after it, -h/--help belong to the publication command.
    gate_args = argv[:argv.index('--')] if '--' in argv else argv
    if '-h' in gate_args or '--help' in gate_args:
        parser.print_help()
        return 0
    if '--' not in argv:
        parser.error('separate publication command with --')
    split = argv.index('--')
    args = parser.parse_args(argv[:split])
    args.command = argv[split+1:]
    try:
        identity, payloads, command = snapshot(args)
        scan(payloads)
        body_record(command, {f['path']: data for f, data in zip(identity['files'], payloads)})
        # Inputs changed during the scan are not what was scanned: stop instead of sending.
        if snapshot(args)[0] != identity:
            raise ValueError('inputs changed during the scan')
        return subprocess.run(command, check=False).returncode
    except Blocked as error:
        # Fixed text only, never body text.
        print('publication-check: ' + str(error) + '; publication blocked', file=sys.stderr)
        return 3
    except (OSError, ValueError, subprocess.SubprocessError):
        # Exceptions may contain secret command arguments or scanner output.
        print('publication-check: verification failed; publication blocked', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
