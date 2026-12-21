"""Offline contract tests for github_board.py. Every gh invocation is mocked."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

if __package__:
    from . import github_board as board
    from .test_buildflow import FIXTURE
else:
    import github_board as board
    from test_buildflow import FIXTURE


REPO = "example/board"
ENDPOINT = f"repos/{REPO}/contents/Buildflow.md"
SHA = "a" * 40
COMMIT = "b" * 40


def response(data):
    return subprocess.CompletedProcess([], 0, json.dumps(data).encode(), b"")


def current(text=FIXTURE, **changes):
    raw = text.replace("\n", "\r\n").encode("utf-8-sig")
    data = dict(type="file", path="Buildflow.md", encoding="base64", sha=SHA,
                content=base64.encodebytes(raw).decode("ascii"))
    return response({**data, **changes})


def accepted():
    return response({"commit": {"sha": COMMIT}, "content": {"path": "Buildflow.md"}})


class GitHubBoardTests(unittest.TestCase):
    def setUp(self):
        mock = patch.object(board.subprocess, "run")
        self.gh = mock.start()
        self.addCleanup(mock.stop)
        for method in ("read_bytes", "read_text", "write_bytes", "write_text"):
            guard = patch.object(Path, method, side_effect=AssertionError("Local ledger access"))
            guard.start()
            self.addCleanup(guard.stop)

    def invoke(self, *args, ok=True):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = board.main(["--repo", REPO, *args])
        self.assertEqual(code, 0 if ok else 1, err.getvalue())
        if not ok:
            self.assertEqual(out.getvalue(), "")
        return out.getvalue() if ok else err.getvalue()

    def test_reads_only_live_main(self):
        self.gh.return_value = current()
        self.assertIn("4 tasks", self.invoke("check"))
        self.assertIn("2 claimable", self.invoke("status"))
        self.assertEqual(len(self.invoke("ready").splitlines()), 2)
        self.assertEqual(self.gh.call_count, 3)
        for call in self.gh.call_args_list:
            self.assertEqual(call.args[0], ["gh", "api", "--hostname", "github.com",
                                            "--method", "GET", ENDPOINT + "?ref=main"])

    def test_conditional_put_via_stdin(self):
        self.gh.side_effect = [current(), accepted()]
        self.assertIn(COMMIT, self.invoke("claim", "1.1", "Alice"))
        self.assertEqual(self.gh.call_count, 2)
        put = self.gh.call_args
        self.assertEqual(put.args[0], ["gh", "api", "--hostname", "github.com",
                                      "--method", "PUT", ENDPOINT, "--input", "-"])
        payload = json.loads(put.kwargs["input"])
        self.assertEqual(payload["sha"], SHA)
        self.assertEqual(payload["branch"], "main")
        raw = base64.b64decode(payload["content"])
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"| ACTIVE | Alice | - |\r\n", raw)
        self.assertIn(b"Existing record", raw)
        self.assertIn(b"Alice claim 1.1", raw)

    def test_live_validation_before_put(self):
        review = FIXTURE.replace("Builds | READY | - | -", "Builds | REVIEW | Alice | passed")
        self.gh.return_value = current(review)
        for args in [("claim", "1.2", "Bob"), ("claim", "1.3", "Bob"),
                     ("approve", "1.1", "alice", "ok"), ("note", "1.1", "Alice", "ab|cd")]:
            self.invoke(*args, ok=False)
        self.assertEqual(self.gh.call_count, 4)
        self.gh.side_effect = [current(review), accepted()]
        self.invoke("approve", "1.1", "Bob", "Verified")
        content = json.loads(self.gh.call_args.kwargs["input"])["content"]
        self.assertIn(b"| DONE | Alice | Verified |", base64.b64decode(content))

    def test_conflict_or_unclear_result_never_retries(self):
        for outcome in [subprocess.CompletedProcess([], 1, b"", b"gh: conflict (HTTP 409)"),
                        subprocess.TimeoutExpired("gh", 45), response({})]:
            with self.subTest(outcome=outcome):
                self.gh.reset_mock()
                self.gh.side_effect = [current(), outcome]
                self.assertIn("Reread", self.invoke("claim", "1.1", "Alice", ok=False))
                self.assertEqual(self.gh.call_count, 2)

    def test_unusable_read_never_writes(self):
        for failed in [current(sha=None), current(encoding="none"), current(content="%"),
                       current("invalid"), FileNotFoundError(), response([]),
                       subprocess.CompletedProcess([], 1, b"", b"gh auth login")]:
            with self.subTest(failed=type(failed)):
                self.gh.reset_mock()
                self.gh.side_effect = [failed]
                self.invoke("claim", "1.1", "Alice", ok=False)
                self.assertEqual(self.gh.call_count, 1)

    def test_reject_path_or_host_override(self):
        for bad in ["a/../x", "a/..", "owner/repo?ref=other", "https://example.org/repo"]:
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                board.main(["--repo", bad, "status"])
        self.gh.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
