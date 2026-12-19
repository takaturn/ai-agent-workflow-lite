#!/usr/bin/env python3
"""Read-only observation of user feedback in Claude Code sessions (Issue #111).

collect --days N  print user utterances and launch-approval counts as JSON
due               print one notice line when a review is due; never fails
mark              record that a review finished

Only `mark` writes, and only under the state directory. Importing this module
has no side effects: the Root exit dispatcher imports `review_due` and `NOTICE`.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

INTERVAL = timedelta(days=7)
NOTICE = ("ユーザーの不満と喜びの見直しの時期です（前回から7日以上）。"
          "`user-feedback-review` の Skill の手順で見直してください。")
HERDR_MARK = "--herdr-worktrees-"
TMP = "-tmp-"
EXCERPT = 300
# Hints only: a match finds a candidate, it never decides that something is a complaint.
FRUSTRATION = ("なぜ", "なんで", "違う", "ちがう", "おかしい", "だめ", "ダメ", "困る", "面倒", "遅い",
               "無駄", "またか", "また同じ", "守って", "言った", "失礼", "もういい", "勝手", "不要",
               "やめて", "信用", "信頼", "不信", "意味がない", "非効率", "後付け", "先延ばし", "残念",
               "諦め", "手間", "品質", "不満", "不十分", "やり直して")
DELIGHT = ("ありがとう", "助かる", "助かった", "良い", "いいね", "素晴らしい", "完璧", "最高",
           "分かりやすい", "わかりやすい", "その通り", "納得", "便利", "うれしい", "嬉しい")


def state_root(environ=None):
    """Same interpretation of XDG_STATE_HOME as root-exit-check.py state_root()."""
    environ = os.environ if environ is None else environ
    raw = environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))
    if not Path(raw).is_absolute():
        raise ValueError("XDG_STATE_HOME must be absolute")
    root = Path(raw).resolve()
    ancestor = root
    while not ancestor.exists():
        ancestor = ancestor.parent
    # Runtime data must stay outside Git so the record is never staged or published.
    # Inherited GIT_* variables (GIT_DIR from a git hook, GIT_CEILING_DIRECTORIES, ...) would make the
    # probe judge another repository or stop discovery early, so the check runs without them.
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    probe = subprocess.run(["git", "-C", str(ancestor), "rev-parse", "--show-toplevel"],
                           capture_output=True, timeout=3, check=False, env=clean)
    if probe.returncode == 0:
        raise ValueError("XDG_STATE_HOME must be outside a Git working tree")
    return root / "ai-agent-workflow-lite"


def record_path(root):
    return Path(root) / "feedback-review" / "last-review.json"


def review_due(root, now=None):
    """True when no valid review was recorded within INTERVAL. Never raises."""
    try:
        now = now or datetime.now(timezone.utc)
        data = json.loads(record_path(root).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1:
            return True
        reviewed = datetime.fromisoformat(data["reviewed_at"])
        if reviewed.tzinfo is None or reviewed > now:
            return True
        return now - reviewed >= INTERVAL
    except Exception:  # noqa: BLE001 - any unreadable record means "due"
        return True


def project_name(path):
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def git_lines(repo, *args):
    run = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=10, check=False)
    if run.returncode != 0:
        raise ValueError(f"git {' '.join(args)} failed")
    return run.stdout.splitlines()


def checkouts(repo, tmp=TMP):
    """Real paths of the main checkout (first) and of its listed worktrees."""
    common = Path(git_lines(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")[0])
    main = os.path.realpath(common.parent)
    paths = [main]
    for line in git_lines(repo, "worktree", "list", "--porcelain"):
        if line.startswith("worktree "):
            path = os.path.realpath(line[len("worktree "):])
            if path not in paths:
                paths.append(path)
    if not project_name(main).startswith(tmp):
        # Evaluation subjects run in copies under /tmp; a /tmp worktree is never read.
        paths = [p for p in paths if not project_name(p).startswith(tmp)]
    return main, paths


def session_dirs(repo, projects, tmp=TMP):
    main_path, paths = checkouts(repo, tmp)
    main = project_name(main_path)
    names = {project_name(p) for p in paths}
    if not projects.is_dir():
        return []
    found = []
    for entry in sorted(projects.iterdir()):
        name = entry.name
        if not entry.is_dir():
            continue
        if name in names or name.startswith(main + HERDR_MARK):
            found.append(entry)
    return found


def utterance_text(message):
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(p for p in parts if isinstance(p, str)) if parts else None
    return None


def excluded(text):
    stripped = text.strip()
    return not stripped or stripped.startswith(("<", "[Request interrupted by user", "Task from Root"))


def signals(text):
    return {"frustration": [w for w in FRUSTRATION if w in text],
            "delight": [w for w in DELIGHT if w in text]}


def parse_time(value):
    if not isinstance(value, str):
        raise TypeError("no timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("naive timestamp")
    return parsed


def inside(cwd, roots):
    if not isinstance(cwd, str) or not cwd:
        return False
    cwd = os.path.realpath(cwd)
    return any(cwd == root or cwd.startswith(root.rstrip("/") + "/") for root in roots)


def read_utterances(dirs, since, roots=None):
    """Folder names are normalised paths, so different checkouts can share a folder;
    with roots given, only rows whose cwd lies inside one of them are counted."""
    seen, sessions, items, skipped, other = set(), set(), [], 0, 0
    for folder in dirs:
        for path in sorted(folder.glob("*.jsonl")):
            try:
                handle = open(path, encoding="utf-8", errors="replace")  # noqa: SIM115
            except OSError:
                skipped += 1
                continue
            with handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                        if not isinstance(row, dict):
                            raise TypeError("not an object")
                    except (ValueError, TypeError):
                        skipped += 1
                        continue
                    if row.get("type") != "user" or row.get("isSidechain") or row.get("isMeta") \
                            or row.get("isCompactSummary"):
                        continue
                    text = utterance_text(row.get("message"))
                    if text is None or excluded(text):
                        continue
                    try:
                        when = parse_time(row.get("timestamp"))
                        day = when.astimezone().date().isoformat()
                    except (ValueError, TypeError, OverflowError):
                        skipped += 1
                        continue
                    if when < since:
                        continue
                    if roots is not None and not inside(row.get("cwd"), roots):
                        other += 1
                        continue
                    # Only a uuid identifies a copy (resume); equal texts without one are separate.
                    uuid = row.get("uuid")
                    if isinstance(uuid, str) and uuid:
                        if uuid in seen:
                            continue
                        seen.add(uuid)
                    session = str(row.get("sessionId") or path.stem)
                    sessions.add(session)
                    items.append({"date": day, "session": session[:8],
                                  "text": text[:EXCERPT], "signals": signals(text), "_at": when})
    items.sort(key=lambda item: item.pop("_at"))
    return items, len(sessions), skipped, other


def approvals(root, since):
    """Count approvals recorded with launch-gate approve; automatic ones (auto-) are not asks (Issue #138)."""
    counts, skipped = {}, 0
    base = Path(root) / "launch-gate"
    if base.is_dir():
        for path in sorted(base.glob("*/state.json")):
            try:
                records = json.loads(path.read_text(encoding="utf-8", errors="replace"))["approvals"]
                if not isinstance(records, list):
                    raise TypeError("approvals is not a list")
            except (OSError, ValueError, TypeError, KeyError):
                skipped += 1
                continue
            for record in records:
                try:
                    if record["reference"].startswith("auto-"):
                        continue
                    when = parse_time(record.get("at"))
                except (ValueError, TypeError, AttributeError, KeyError):
                    skipped += 1
                    continue
                if when >= since:
                    counts[path.parent.name] = counts.get(path.parent.name, 0) + 1
    return {"tasks": len(counts), "tasks_with_multiple": sum(1 for n in counts.values() if n >= 2),
            "total": sum(counts.values())}, skipped


def collect(args):
    root = state_root()
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=args.days)
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    projects = Path(args.projects_dir or config / "projects")
    dirs = session_dirs(Path(args.repo), projects)
    items, sessions, skipped, other = read_utterances(dirs, since, checkouts(Path(args.repo))[1])
    approval, approval_skipped = approvals(root, since)
    print(json.dumps({
        "period": {"days": args.days, "since": since.isoformat(), "until": now.isoformat()},
        "directories": len(dirs), "sessions": sessions,
        "counts": {"utterances": len(items),
                   "frustration": sum(1 for i in items if i["signals"]["frustration"]),
                   "delight": sum(1 for i in items if i["signals"]["delight"])},
        "approvals": approval, "skipped_lines": skipped + approval_skipped, "other_cwd_lines": other,
        "utterances": items}, ensure_ascii=False, indent=1))
    return 0


def mark(_args):
    path = record_path(state_root())
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    data = json.dumps({"version": 1, "reviewed_at": datetime.now(timezone.utc).isoformat()}) + "\n"
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(tmp, flags, 0o600), "w") as handle:
            handle.write(data)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    print(f"recorded {path}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--days", type=int, default=7)
    c.add_argument("--repo", default=".")
    c.add_argument("--projects-dir", help="defaults to $CLAUDE_CONFIG_DIR/projects, else ~/.claude/projects")
    sub.add_parser("due")
    sub.add_parser("mark")
    args = parser.parse_args(argv)
    if args.command == "due":
        try:
            due = review_due(state_root())
        except Exception:  # noqa: BLE001 - due is silent on any failure
            due = False
        if due:
            print(NOTICE)
        return 0
    try:
        if args.command == "collect":
            if args.days < 1:
                raise ValueError("--days must be at least 1")
            return collect(args)
        return mark(args)
    except (ValueError, OSError, OverflowError, IndexError, subprocess.SubprocessError) as error:
        print(f"feedback-observe: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
