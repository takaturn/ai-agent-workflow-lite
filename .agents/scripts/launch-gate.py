#!/usr/bin/env python3
"""Task-wide, fail-closed reservation ledger for the Herdr runner."""
import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

# Stored in every state header and checked on read, so the text stays fixed;
# a slot covers Herdr children (run-agent). run-eval has had no runner since Issue #134:
# old states that name it still load, but new plans, approvals and reservations refuse it.
UNIT = "reserved child launch slots"
PATHS = ("run-agent", "run-eval")
NEW_PATHS = ("run-agent",)
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
PLAN_LIMIT = 20
PLAN_MAX_BYTES = 65536
PLAN_LOG = "plan-confirmations.jsonl"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,127}\Z")


def fail(message):
    raise ValueError(message)


def now():
    return datetime.now(timezone.utc).isoformat()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail("duplicate task state key")
        result[key] = value
    return result


def state_home(worktree):
    raw = os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))
    if not Path(raw).is_absolute():
        fail("XDG_STATE_HOME must be absolute")
    home = Path(raw).resolve()
    if worktree and (home == worktree or worktree in home.parents):
        fail("state home must be outside the worktree")
    return home / "ai-agent-workflow-lite" / "launch-gate"


def timestamp(value):
    if not isinstance(value, str) or not value:
        fail("invalid timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        fail("timestamp must include timezone")
    return parsed


def validate(data, task_id):
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int or
            data["schema_version"] != 1 or data.get("task_id") != task_id or
            data.get("unit") != UNIT):
        fail("invalid task state header")
    if set(data) != {"schema_version", "task_id", "unit", "approvals", "reservations", "stop", "usage", "pricing"}:
        fail("unexpected task state fields")
    approvals = data.get("approvals")
    reservations = data.get("reservations")
    stop = data.get("stop")
    if not isinstance(approvals, list) or not isinstance(reservations, list) or not isinstance(stop, dict):
        fail("invalid task state records")
    if data.get("usage") != "unknown" or data.get("pricing") != "unknown":
        fail("invalid usage/pricing state")
    if stop.get("reason") not in (None, "limit_reached", "explicit_stop") or not isinstance(stop.get("at"), (str, type(None))):
        fail("invalid stop state")
    if set(stop) != {"reason", "at"}:
        fail("unexpected stop state fields")
    if (stop["reason"] is None) != (stop["at"] is None):
        fail("inconsistent stop state")
    if stop["at"] is not None:
        timestamp(stop["at"])
    total = 0
    approval_refs = set()
    for item in approvals:
        if not isinstance(item, dict) or not isinstance(item.get("reference"), str) or not item["reference"].strip():
            fail("invalid approval reference")
        if set(item) != {"at", "reference", "provider", "model", "paths", "additional_launches"}:
            fail("unexpected approval fields")
        if not isinstance(item.get("at"), str) or not isinstance(item.get("provider"), str) or not item["provider"] or not isinstance(item.get("model"), str) or not item["model"]:
            fail("invalid approval identity")
        if type(item.get("additional_launches")) is not int or item["additional_launches"] <= 0:
            fail("invalid approval allowance")
        paths = item.get("paths")
        if (not isinstance(paths, list) or not paths or
                any(not isinstance(path, str) or path not in PATHS for path in paths) or
                len(paths) != len(set(paths))):
            fail("invalid approved paths")
        if item["reference"] in approval_refs:
            fail("duplicate approval event reference")
        approval_refs.add(item["reference"])
        timestamp(item["at"])
        total += item["additional_launches"]
    ids = set()
    consumed = [0] * len(approvals)
    for item in reservations:
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str) or
                not item["id"] or item["id"] in ids):
            fail("invalid reservation id")
        expected = {"id", "at", "status", "provider", "model", "path", "worktree", "run_id", "approval_index"}
        if item.get("status") != "reserved":
            expected.add("finished_at")
        if set(item) != expected:
            fail("unexpected reservation fields")
        ids.add(item["id"])
        if item.get("status") not in ("reserved", "returned", "failed", "interrupted", "prelaunch_error"):
            fail("invalid reservation status")
        if not all(isinstance(item.get(key), str) and item[key] for key in ("at", "provider", "model", "path", "worktree", "run_id")):
            fail("invalid reservation identity")
        index = item["approval_index"]
        if type(index) is not int or not 0 <= index < len(approvals):
            fail("invalid approval index")
        approval = approvals[index]
        if not (item["provider"] == approval["provider"] and item["model"] == approval["model"] and item["path"] in approval["paths"]):
            fail("reservation lacks matching approval")
        consumed[index] += 1
        if consumed[index] > approval["additional_launches"]:
            fail("approval allowance exceeded")
        if timestamp(item["at"]) < timestamp(approval["at"]):
            fail("reservation predates approval")
        if item["status"] != "reserved" and not isinstance(item.get("finished_at"), str):
            fail("invalid reservation outcome")
        if item["status"] != "reserved" and timestamp(item["finished_at"]) < timestamp(item["at"]):
            fail("outcome predates reservation")
    if len(reservations) > total:
        fail("reservations exceed allowance")
    if stop["reason"] == "limit_reached" and len(reservations) < total:
        fail("stale limit stop state")
    return total


def write_atomic(path, data):
    encoded = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode()
    fd, name = tempfile.mkstemp(prefix=".state.", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def read_plan(path, worktree, task_id):
    """Read the plan exactly once; hash, display, and record from these bytes."""
    plan_path = Path(path)
    if not plan_path.is_absolute():
        fail("plan path must be absolute")
    fd = os.open(plan_path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        # Check the location of the file actually opened, not of a path that may change.
        opened = Path(os.readlink(f"/proc/self/fd/{fd}"))
        if opened == worktree or worktree in opened.parents:
            fail("plan file must be outside the worktree")
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            fail("plan file must be a regular file owned by the current user")
        if stat.S_IMODE(info.st_mode) != 0o600:
            fail("plan file mode must be 0600")
        raw = os.read(fd, PLAN_MAX_BYTES + 1)
    finally:
        os.close(fd)
    if len(raw) > PLAN_MAX_BYTES:
        fail("plan file too large")
    plan = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(plan, dict) or not {"task_id", "launches"} <= set(plan) <= {"task_id", "launches", "label"}:
        fail("plan must contain task_id, launches and optionally label")
    if "label" in plan and not (isinstance(plan["label"], str) and ID.fullmatch(plan["label"])):
        fail("invalid plan label")
    if plan["task_id"] != task_id:
        fail("plan task_id does not match --task-id")
    launches = plan["launches"]
    if not isinstance(launches, list) or not launches:
        fail("plan launches must be a non-empty list")
    seen = set()
    for item in launches:
        if not isinstance(item, dict) or not {"provider", "model", "count"} <= set(item) <= {"provider", "model", "count", "path"}:
            fail("plan launch must contain provider, model, count and optionally path")
        if item.setdefault("path", "run-agent") not in NEW_PATHS:
            fail("invalid plan path")
        if not all(isinstance(item[k], str) and NAME.fullmatch(item[k]) for k in ("provider", "model")):
            fail("invalid plan provider/model")
        if type(item["count"]) is not int or item["count"] <= 0:
            fail("plan count must be a positive integer")
        key = (item["provider"], item["model"], item["path"])
        if key in seen:
            fail("duplicate provider/model/path in plan")
        seen.add(key)
    total = sum(item["count"] for item in launches)
    if total > PLAN_LIMIT:
        fail(f"plan total {total} exceeds limit {PLAN_LIMIT}")
    return raw, plan, total


def show_plan(plan, digest, total):
    print("Launch approval plan (normalized):")
    print(json.dumps(plan, indent=2, sort_keys=True))
    print("plan sha256: " + digest)
    for item in plan["launches"]:
        print(f"  >> {item['provider']} / {item['model']}: {item['count']} launches (path {item['path']})")
    print(f"  >> TOTAL: {total} launches for task {plan['task_id']}")
    print("To record after reading the plan above, run:  --confirm " + digest[:8])


def used_plans(log_file):
    if not log_file.exists():
        return set()
    if log_file.is_symlink():
        fail("plan confirmation log must not be a symlink")
    result = set()
    with log_file.open("r", encoding="utf-8") as stream:
        lines = stream.read().split("\n")
        # The last element is "" after a complete record; anything else is an
        # interrupted append and is ignored so a retry can complete it.
        for line in lines[:-1]:
            entry = json.loads(line, object_pairs_hook=unique_object)
            if not isinstance(entry, dict) or not isinstance(entry.get("plan_sha256"), str):
                fail("invalid plan confirmation log")
            result.add(entry["plan_sha256"])
    return result


def run(args):
    if not ID.fullmatch(args.task_id):
        fail("invalid task ID")
    if not Path(args.worktree).is_absolute():
        fail("worktree must be absolute")
    worktree = Path(args.worktree).resolve()
    parent = state_home(worktree)
    task_dir = parent / args.task_id
    if args.command == "show-plan":
        # Display only: never create state directories or files.
        if task_dir.is_symlink() or (task_dir.resolve() == worktree or worktree in task_dir.resolve().parents):
            fail("task state directory must be outside the worktree")
        raw, plan, plan_total = read_plan(args.plan, worktree, args.task_id)
        digest = hashlib.sha256(raw).hexdigest()
        if digest in used_plans(task_dir / PLAN_LOG):
            fail("plan already used; write a new plan for additional launches")
        show_plan(plan, digest, plan_total)
        return
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    task_dir.mkdir(exist_ok=True, mode=0o700)
    if task_dir.is_symlink() or (worktree and (task_dir.resolve() == worktree or worktree in task_dir.resolve().parents)):
        fail("task state directory must be outside the worktree")
    state_file = task_dir / "state.json"
    if state_file.is_symlink():
        fail("task state file must not be a symlink")
    log_file = task_dir / PLAN_LOG
    if args.command == "approve-plan":
        raw, plan, plan_total = read_plan(args.plan, worktree, args.task_id)
        digest = hashlib.sha256(raw).hexdigest()
        if digest in used_plans(log_file):
            fail("plan already used; write a new plan for additional launches")
        if not re.fullmatch(r"[0-9a-f]{8}", args.confirm or "") or args.confirm != digest[:8]:
            fail("--confirm must be the first 8 characters of the plan sha256 shown by show-plan; nothing recorded")
    with open(task_dir / ".lock", "a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if state_file.exists():
            with state_file.open("r", encoding="utf-8") as stream:
                data = json.load(stream, object_pairs_hook=unique_object)
            total = validate(data, args.task_id)
        elif args.command in ("approve", "approve-plan"):
            data = {"schema_version": 1, "task_id": args.task_id, "unit": UNIT,
                    "approvals": [], "reservations": [], "stop": {"reason": None, "at": None},
                    "usage": "unknown", "pricing": "unknown"}
            total = 0
        else:
            fail("approved task policy absent")
        if args.command == "approve":
            if (not args.approval_ref.strip() or not args.provider.strip() or
                    not args.model.strip() or args.additional_launches <= 0):
                fail("approval reference and positive additional allowance required")
            if len(args.paths) != len(set(args.paths)):
                fail("duplicate approved path")
            previous = next((a for a in data["approvals"] if a["reference"] == args.approval_ref), None)
            if previous is not None:
                if (previous["provider"] != args.provider or previous["model"] != args.model or
                        set(previous["paths"]) != set(args.paths) or
                        previous["additional_launches"] != args.additional_launches):
                    fail("approval reference already exists with different parameters")
                print(json.dumps({"task_id": args.task_id, "allowance": total,
                                  "used": len(data["reservations"]), "approval_recorded": False}))
                return
            data["approvals"].append({"at": now(), "reference": args.approval_ref,
                "provider": args.provider, "model": args.model, "paths": args.paths,
                "additional_launches": args.additional_launches})
            if data["stop"]["reason"] == "limit_reached":
                data["stop"] = {"reason": None, "at": None}
            write_atomic(state_file, data)
            print(json.dumps({"task_id": args.task_id, "allowance": total + args.additional_launches,
                              "used": len(data["reservations"]), "approval_recorded": True}))
        elif args.command == "approve-plan":
            if digest in used_plans(log_file):
                fail("plan already used; write a new plan for additional launches")
            added = 0
            refs = []
            for number, item in enumerate(plan["launches"], 1):
                reference = f"{digest[:16]}-{number}"
                refs.append(reference)
                previous = next((a for a in data["approvals"] if a["reference"] == reference), None)
                if previous is not None:
                    if (previous["provider"] != item["provider"] or previous["model"] != item["model"] or
                            previous["paths"] != [item["path"]] or
                            previous["additional_launches"] != item["count"]):
                        fail("approval reference already exists with different parameters; nothing recorded")
                    continue
                data["approvals"].append({"at": now(), "reference": reference,
                    "provider": item["provider"], "model": item["model"], "paths": [item["path"]],
                    "additional_launches": item["count"]})
                added += item["count"]
            if log_file.is_symlink():
                fail("plan confirmation log must not be a symlink")
            # Open the provenance log before touching state so an unwritable log records nothing.
            log_fd = os.open(log_file, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            # Drop an interrupted (newline-less) tail left by a crash, under the lock.
            existing = os.pread(log_fd, os.fstat(log_fd).st_size, 0)
            if existing and not existing.endswith(b"\n"):
                os.ftruncate(log_fd, existing.rfind(b"\n") + 1)
            log_stream = os.fdopen(log_fd, "a", encoding="utf-8")
            if added:
                if data["stop"]["reason"] == "limit_reached":
                    data["stop"] = {"reason": None, "at": None}
                validate(data, args.task_id)
                write_atomic(state_file, data)
            with log_stream as stream:
                stream.write(json.dumps({"plan_sha256": digest, "confirmed_at": now(),
                                         "source": "terminal_confirmation", "approval_refs": refs},
                                        sort_keys=True) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            print(json.dumps({"task_id": args.task_id, "allowance": total + added,
                              "used": len(data["reservations"]), "approval_recorded": bool(added),
                              "plan_sha256": digest}))
        elif args.command == "reserve":
            if data["stop"]["reason"] is not None:
                fail("task stopped: " + data["stop"]["reason"])
            if not any(args.provider == a["provider"] and args.model == a["model"] and args.path in a["paths"] for a in data["approvals"]):
                fail("provider/model/path not approved")
            if len(data["reservations"]) >= total:
                data["stop"] = {"reason": "limit_reached", "at": now()}
                write_atomic(state_file, data)
                fail("task launch limit reached")
            selected = next((i for i, approval in enumerate(data["approvals"])
                             if args.provider == approval["provider"] and args.model == approval["model"]
                             and args.path in approval["paths"]
                             and sum(r["approval_index"] == i for r in data["reservations"]) < approval["additional_launches"]), None)
            if selected is None:
                fail("matching approval allowance exhausted")
            reservation_id = str(uuid4())
            data["reservations"].append({"id": reservation_id, "at": now(), "status": "reserved",
                "provider": args.provider, "model": args.model, "path": args.path,
                "worktree": str(worktree), "run_id": args.run_id, "approval_index": selected})
            if len(data["reservations"]) == total:
                data["stop"] = {"reason": "limit_reached", "at": now()}
            write_atomic(state_file, data)
            print(reservation_id)
        elif args.command == "finish":
            item = next((r for r in data["reservations"] if r["id"] == args.reservation_id), None)
            if item is None or item["status"] != "reserved":
                fail("reservation absent or already finalized")
            item["status"] = args.outcome
            item["finished_at"] = now()
            write_atomic(state_file, data)
        elif args.command == "stop":
            data["stop"] = {"reason": "explicit_stop", "at": now()}
            write_atomic(state_file, data)
        elif args.command == "status":
            print(json.dumps(data, indent=2, sort_keys=True))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task-id", required=True, help="stable ID shared across worktrees and resumes")
    parser.add_argument("--worktree", required=True, help="absolute worktree path for external-state check")
    sub = parser.add_subparsers(dest="command", required=True)
    approve = sub.add_parser("approve", help="record externally obtained user approval attestation")
    approve.add_argument("--approval-ref", required=True)
    approve.add_argument("--provider", required=True)
    approve.add_argument("--model", required=True)
    approve.add_argument("--additional-launches", type=int, required=True)
    approve.add_argument("--paths", nargs="+", choices=NEW_PATHS, required=True)
    show = sub.add_parser("show-plan", help="display a launch plan and its sha256 without recording")
    show.add_argument("--plan", required=True, help="absolute path to a 0600 plan JSON outside the worktree")
    plan = sub.add_parser("approve-plan", help="record all pairs of a plan shown by show-plan, at once")
    plan.add_argument("--plan", required=True, help="absolute path to a 0600 plan JSON outside the worktree")
    plan.add_argument("--confirm", required=True, help="first 8 characters of the sha256 printed by show-plan")
    reserve = sub.add_parser("reserve")
    reserve.add_argument("--provider", required=True)
    reserve.add_argument("--model", required=True)
    reserve.add_argument("--path", choices=NEW_PATHS, required=True)
    reserve.add_argument("--run-id", required=True)
    finish = sub.add_parser("finish")
    finish.add_argument("--reservation-id", required=True)
    finish.add_argument("--outcome", choices=("returned", "failed", "interrupted", "prelaunch_error"), required=True)
    sub.add_parser("stop")
    sub.add_parser("status")
    args = parser.parse_args()
    try:
        run(args)
    except (ValueError, OSError, json.JSONDecodeError, UnicodeError) as error:
        print("launch-gate: " + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
