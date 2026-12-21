"""Claim and review tasks in one shared local Buildflow.md. Python 3.9+, no packages."""

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import unicodedata


MASTER = Path(__file__).resolve().parents[1] / "Buildflow.md"
HEADER = ["ID", "Role", "Scope", "Depends", "Task", "Done when", "State", "Claim", "Evidence"]
HELD = {"ACTIVE", "REVIEW", "BLOCKED"}
TRANSITIONS = {
    "claim": ({"READY"}, "ACTIVE"),
    "note": (HELD, None),
    "block": ({"ACTIVE"}, "BLOCKED"),
    "resume": ({"BLOCKED"}, "ACTIVE"),
    "release": (HELD, "READY"),
    "submit": ({"ACTIVE"}, "REVIEW"),
    "return": ({"REVIEW"}, "ACTIVE"),
    "approve": ({"REVIEW"}, "DONE"),
}
HANDLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
TASK_ID = re.compile(r"[0-9]+\.[0-9]+")
LOG = "## Activity log"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


@dataclass
class Task:
    line: int
    fields: list
    scopes: set
    depends: list

    @property
    def state(self):
        return self.fields[6]

    @property
    def owner(self):
        return self.fields[7]


def cells(line):
    return [value.strip() for value in line.strip()[1:-1].split("|")]


def parse(lines):
    """Read only the task tables. Reject partial tables instead of dropping rows."""
    tasks = {}
    phase = log = None
    in_table = False
    for i, line in enumerate(lines):
        if line.startswith("## "):
            require(log is None, f"{LOG} must be the last section")
            if line.strip() == LOG:
                log = i
            match = re.match(r"## Phase (\d+)\b", line)
            phase = match[1] if match else None
        if not line.strip().startswith("|"):
            require(not re.match(r"\s*\d+\.\d+\s*\|", line),
                    f"Missing opening pipe on task row {i+1}")
            in_table = False
            continue
        row = cells(line)
        if row == HEADER:
            require(phase and line.rstrip().endswith("|"), f"Bad table header on line {i+1}")
            require(i + 2 < len(lines) and lines[i+1].lstrip().startswith("|")
                    and re.match(r"\s*\|\s*\d+\.\d+\s*\|", lines[i+2]),
                    f"Expected a separator and at least one task after line {i+1}")
            in_table = True
            header = i
            continue
        if not in_table:
            require(not TASK_ID.fullmatch(row[0]), f"Orphan task on line {i+1}")
            continue
        require(len(row) == len(HEADER) and line.rstrip().endswith("|") and all(row),
                f"Malformed task table on line {i+1}")
        if i == header + 1:
            require(all(re.fullmatch(r":?-+:?", cell) for cell in row),
                    f"Expected Markdown separator on line {i+1}")
            continue
        key = row[0]
        require(TASK_ID.fullmatch(key) and key.split(".")[0] == phase, f"Invalid task ID {key}")
        require(key not in tasks, f"Duplicate ID {key}")
        tokens = [s.strip() for s in row[2].split(",")]
        require(all(HANDLE.fullmatch(s) for s in tokens), f"{key} has an invalid scope token")
        scopes = {s.casefold() for s in tokens}
        require(len(scopes) == len(tokens), f"{key} repeats a scope")
        deps = [] if row[3] == "-" else [d.strip() for d in row[3].split(",")]
        tasks[key] = Task(i, row, scopes, deps)
    require(log is not None and tasks, f"Expected phase tables and {LOG} at the end")
    validate(tasks)
    return tasks


def validate(tasks):
    seen, visiting, occupied = set(), set(), {}

    def visit(key):
        if key in seen:
            return
        require(key in tasks, f"Unknown dependency {key}")
        require(key not in visiting, f"Dependency cycle at {key}")
        visiting.add(key)
        for dep in tasks[key].depends:
            visit(dep)
        visiting.remove(key)
        seen.add(key)

    for key, t in tasks.items():
        visit(key)
        require(t.state in HELD | {"READY", "DONE"}, f"{key} has unknown state {t.state}")
        if t.state == "READY":
            require(t.owner == "-", f"{key} cannot be READY with an owner")
            continue
        require(HANDLE.fullmatch(t.owner), f"{key} has no valid owner")
        require(all(tasks[d].state == "DONE" for d in t.depends), f"{key} has unfinished dependencies")
        if t.state in {"REVIEW", "DONE", "BLOCKED"}:
            require(t.fields[8] != "-", f"{key} needs evidence or a reason")
        if t.state in HELD:
            for scope in t.scopes:
                require(scope not in occupied, f"{scope} already held by {occupied.get(scope)}")
                occupied[scope] = key


def ready(tasks):
    occupied = {s for t in tasks.values() if t.state in HELD for s in t.scopes}
    for t in tasks.values():
        if (t.state == "READY" and not t.scopes & occupied
                and all(tasks[d].state == "DONE" for d in t.depends)):
            yield t


def status(tasks):
    available = {t.fields[0] for t in ready(tasks)}
    phases = {}
    for key, t in tasks.items():
        counts = phases.setdefault("Phase " + key.split(".")[0], Counter())
        counts[t.state] += 1
        counts["claimable"] += key in available
        counts["total"] += 1
    totals = Counter()
    for counts in phases.values():
        totals.update(counts)
    phases["Total"] = totals
    for phase, counts in phases.items():
        print(f"{phase} | {counts['DONE']}/{counts['total']} approved | "
              f"{counts['claimable']} claimable | {counts['BLOCKED']} blocked | "
              f"{counts['ACTIVE']} active | {counts['REVIEW']} in review")
    for key, t in tasks.items():
        if t.state in HELD:
            print(f"{key} | {t.state} | {t.owner} | {t.fields[4]}")


def change(lines, tasks, args):
    key, action, actor = args.id, args.command, args.actor
    require(key in tasks, f"Unknown task {key}")
    require(HANDLE.fullmatch(actor), "Use a simple alphanumeric handle with optional . _ -")
    t = tasks[key]
    allowed, new_state = TRANSITIONS[action]
    previous = t.state
    require(previous in allowed, f"Cannot {action} {key} from {previous}")
    if action in {"approve", "return"}:
        require(actor.casefold() != t.owner.casefold(), "Review requires a different actor")
    elif action != "claim":
        require(actor == t.owner, f"{key} belongs to {t.owner}")
    message = getattr(args, "message", None)
    if message is not None:
        require(message.strip() not in {"", "-"} and len(message) <= 1000
                and not any(c in "|`<>[]" or unicodedata.category(c)[0] == "C"
                            or c in "\u2028\u2029" for c in message),
                "Provide a plain, single-line note without pipes, backticks, brackets or HTML")
        message = message.strip()
    if action == "claim":
        t.fields[7:] = [actor, "-"]
    if action == "release":
        t.fields[7] = "-"
    if message:
        t.fields[8] = message
    t.fields[6] = new_state or previous
    validate(tasks)
    lines[t.line] = "| " + " | ".join(t.fields) + " |"
    utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = f"- {utc} {actor} {action} {key} {previous} → {t.state}"
    lines.append(entry + (" — " + message if message else ""))
    return lines[-1]


@contextmanager
def exclusive(path):
    lock = path.with_name(path.name + ".lock")
    try:
        handle = lock.open("x", encoding="utf-8")
    except FileExistsError:
        raise ValueError(f"Busy: {lock}. Retry. If stale, verify its PID has stopped "
                         "and no writer is active before removing the lock.") from None
    try:
        with handle:
            handle.write(f"PID {os.getpid()}\n")
        yield
    finally:
        lock.unlink()


def replace(path, old, content):
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(filename, stat.S_IMODE(path.stat().st_mode))
        require(path.read_bytes() == old, "Master changed outside the helper. Reread it and retry.")
        os.replace(filename, path)
    finally:
        Path(filename).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", type=Path, default=MASTER, help="canonical shared Buildflow.md")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    commands.add_parser("status")
    commands.add_parser("ready")
    for action in TRANSITIONS:
        sub = commands.add_parser(action)
        sub.add_argument("id")
        sub.add_argument("actor")
        if action not in {"claim", "resume"}:
            sub.add_argument("message")
    args = parser.parse_args()
    try:
        path = args.master.resolve(strict=True)
        if args.command in {"check", "ready", "status"}:
            tasks = parse(path.read_text(encoding="utf-8-sig").splitlines())
            if args.command == "check":
                print(f"OK: {len(tasks)} tasks in {path}")
            elif args.command == "status":
                status(tasks)
            else:
                for task in ready(tasks):
                    print(" | ".join(task.fields[:6]))
        else:
            with exclusive(path):
                raw = path.read_bytes()
                encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
                newline = "\r\n" if b"\r\n" in raw else "\n"
                lines = raw.decode(encoding).splitlines()
                entry = change(lines, parse(lines), args)
                replace(path, raw, (newline.join(lines) + newline).encode(encoding))
            print(entry)
    except (OSError, ValueError) as error:
        print(f"buildflow: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
