#!/usr/bin/env python3
"""Write per-step durations of this workflow run to $GITHUB_STEP_SUMMARY.

Reads the run's jobs JSON (from `gh api`, or a file given as argv[1]) and
flags the review triggers of tests/README.md. It never fails the workflow.
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# Seconds, tests/README.md (provisional). Jobs run in parallel, so the limit
# applies to each job's test steps, not to their sum across jobs (Issue #74).
JOB_LIMIT = 50
STEP_LIMIT = 20
# Network-dependent preparation is excluded from the total.
PREPARATION = re.compile(r'^(Set up job|Complete job|Run actions/|Post |Install |Step times)')


def seconds(step):
    parse = lambda value: datetime.fromisoformat(value.replace('Z', '+00:00'))
    return (parse(step['completed_at']) - parse(step['started_at'])).total_seconds()


def report(jobs):
    lines = ['## Step times', '', '| job | step | s | |', '|---|---|---:|---|']
    totals = {}
    over = []
    for job in jobs:
        for step in job.get('steps', []):
            if not step.get('started_at') or not step.get('completed_at'):
                continue
            value = seconds(step)
            preparation = bool(PREPARATION.match(step['name']))
            mark = 'preparation' if preparation else ''
            if not preparation:
                totals[job['name']] = totals.get(job['name'], 0.0) + value
                if value > STEP_LIMIT:
                    mark = f'> {STEP_LIMIT}s'
                    over.append(step['name'])
            lines.append(f"| {job['name']} | {step['name']} | {value:.0f} | {mark} |")
    lines.append('')
    for name, total in totals.items():
        lines.append(f'Test steps of job {name}: {total:.0f}s')
    lines.append(f'(review trigger: one job > {JOB_LIMIT}s, or one step > {STEP_LIMIT}s)')
    if any(total > JOB_LIMIT for total in totals.values()) or over:
        lines.append('**Review trigger reached** — see tests/README.md.')
    return '\n'.join(lines) + '\n'


def main():
    try:
        if len(sys.argv) > 1:
            data = json.loads(Path(sys.argv[1]).read_text())
        else:
            path = (f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/runs/"
                    f"{os.environ['GITHUB_RUN_ID']}/attempts/{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}/jobs")
            data = json.loads(subprocess.run(['gh', 'api', path], check=True,
                                             capture_output=True, text=True).stdout)
        text = report(data['jobs'])
    except Exception as error:  # noqa: BLE001 -- timing is informational only.
        text = f'## Step times\n\nunavailable: {type(error).__name__}\n'
    target = os.environ.get('GITHUB_STEP_SUMMARY')
    if target:
        with open(target, 'a') as summary:
            summary.write(text)
    print(text, end='')


if __name__ == '__main__':
    main()
