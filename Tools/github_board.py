"""Read or update main:Buildflow.md on GitHub. No local ledger access.

Use a signed-in GitHub CLI for this helper. A separate GitHub connector workflow
may leave gh logged out. Use the same live file and conditional updates there.
Writes publish one commit immediately. Use public-safe notes and actor handles.
Handles identify collaborators by convention. GitHub authorizes the signed-in
account, so a handle alone does not prove reviewer identity.

An invalid ledger, missing access or a protected branch can prevent a change.
Never retry blindly after a conflict, timeout or interruption. Read the live
board and its Activity log to check whether the change landed before proceeding.
"""

import argparse
import base64
import json
import re
import subprocess
import sys

if __package__:
    from . import buildflow
else:
    import buildflow


NAME = "Buildflow.md"
BRANCH = "main"
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
MAX_SIZE = 1024 * 1024  # Stay within the Contents API's inline Base64 read limit.
REREAD = "Reread main:Buildflow.md and the Activity log before taking further action."


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", required=True, metavar="OWNER/REPO")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "status", "ready"):
        commands.add_parser(name)
    for name in buildflow.TRANSITIONS:
        sub = commands.add_parser(name)
        sub.add_argument("id")
        sub.add_argument("actor")
        if name not in {"claim", "resume"}:
            sub.add_argument("message")
    args = parser.parse_args(argv)
    if not REPO.fullmatch(args.repo) or args.repo.split("/")[1] in {".", ".."}:
        parser.error("expected a GitHub repository in OWNER/REPO form")
    return args


def api(endpoint, payload=None):
    """Send one request. Avoid echoing credentials, private CLI diagnostics or payloads."""
    command = ["gh", "api", "--hostname", "github.com"]
    body = b""
    if payload is None:
        command += ["--method", "GET", endpoint + "?ref=" + BRANCH]
    else:
        command += ["--method", "PUT", endpoint, "--input", "-"]
        body = json.dumps(payload).encode("utf-8")
    try:
        result = subprocess.run(command, input=body, capture_output=True, timeout=45)
    except FileNotFoundError:
        raise ValueError("GitHub CLI missing. Use signed-in gh or the separate GitHub connector workflow.") from None
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("GitHub CLI failed or timed out.") from None
    if result.returncode:
        if b"HTTP 409" in result.stderr or b"HTTP 422" in result.stderr:
            raise ValueError("GitHub reported a conflict or validation error. No automatic retry.")
        raise ValueError("GitHub request failed. Check gh auth status, access, branch rules and connectivity. "
                         "The GitHub connector workflow does not need a gh login.")
    try:
        data = json.loads(result.stdout)
    except ValueError:
        raise ValueError("Unreadable GitHub response.") from None
    buildflow.require(isinstance(data, dict), "Unexpected GitHub response.")
    return data


def read_board(endpoint):
    data = api(endpoint)
    buildflow.require(data.get("type") == "file" and data.get("path") == NAME
                      and data.get("encoding") == "base64" and isinstance(data.get("content"), str)
                      and isinstance(data.get("sha"), str) and SHA.fullmatch(data["sha"]),
                      "Expected an existing Buildflow.md with Base64 content and a file SHA.")
    raw = base64.b64decode("".join(data["content"].split()), validate=True)
    encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    newline = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode(encoding)
    buildflow.require(not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", text),
                      "Unexpected control characters in remote ledger.")
    return text.splitlines(), encoding, newline, data["sha"]


def publish(endpoint, sha, args, content):
    buildflow.require(len(content) <= MAX_SIZE, "Board would exceed the inline read limit of 1 MiB.")
    payload = {
        "message": f"Buildflow {args.command} {args.id} by {args.actor}",
        "content": base64.b64encode(content).decode("ascii"),
        "sha": sha,
        "branch": BRANCH,
    }
    try:
        result = api(endpoint, payload)
        commit, file = result.get("commit"), result.get("content")
        buildflow.require(isinstance(commit, dict) and isinstance(commit.get("sha"), str)
                          and SHA.fullmatch(commit["sha"]) and isinstance(file, dict)
                          and file.get("path") == NAME, "Missing commit confirmation.")
    except (ValueError, KeyboardInterrupt) as error:
        raise ValueError(f"Update unconfirmed. {error} {REREAD}") from None
    return commit["sha"]


def main(argv=None):
    args = arguments(argv)
    endpoint = f"repos/{args.repo}/contents/{NAME}"
    try:
        lines, encoding, newline, sha = read_board(endpoint)
        tasks = buildflow.parse(lines)
        if args.command == "check":
            print(f"OK: {len(tasks)} tasks in {args.repo}@{BRANCH}:{NAME} ({sha})")
        elif args.command == "status":
            buildflow.status(tasks)
        elif args.command == "ready":
            for task in buildflow.ready(tasks):
                print(" | ".join(task.fields[:6]))
        else:
            entry = buildflow.change(lines, tasks, args)
            content = (newline.join(lines) + newline).encode(encoding)
            commit = publish(endpoint, sha, args, content)
            print(entry)
            print(f"https://github.com/{args.repo}/commit/{commit}")
    except ValueError as error:
        print(f"github_board: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
