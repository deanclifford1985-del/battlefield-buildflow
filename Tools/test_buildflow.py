"""Run with python Tools/test_buildflow.py. All data is in temporary folders."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().with_name("buildflow.py")
TABLE = """| ID | Role | Scope | Depends | Task | Done when | State | Claim | Evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |"""
FIXTURE = f"""# Fixture

## Phase 1 — Prototype

{TABLE}
| 1.1 | Lead | repo, scene | - | Setup | Builds | READY | - | - |
| 1.2 | Test | scene | - | Smoke test | Runs | READY | - | - |
| 1.3 | Dev | server | 1.1 | Host | Connects | READY | - | - |

## Phase 2 — More

{TABLE}
| 2.1 | Test | ui | 1.1, 1.2 | Menu | Works | READY | - | - |

## Activity log

- Existing record
"""


class BuildflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "Shared test.md"
        self.file.write_bytes(FIXTURE.replace("\n", "\r\n").encode("utf-8-sig"))

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), "--master", str(self.file), *args],
                              cwd=self.file.parent, capture_output=True, encoding="utf-8", timeout=30)

    def ok(self, *args):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def reject(self, *args):
        before = self.file.read_bytes()
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 1, result)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(before, self.file.read_bytes())
        return result.stderr

    def test_review_and_gates(self):
        self.assertIn("4 tasks", self.ok("check"))
        self.assertEqual(len(self.ok("ready").splitlines()), 2)
        self.reject("claim", "1.3", "Bob")
        self.reject("approve", "9.9", "Bob", "ok")
        self.ok("claim", "1.1", "Alice")
        self.assertEqual(self.ok("ready"), "")
        self.reject("submit", "1.1", "Bob", "ok")
        self.ok("note", "1.1", "Alice", "In progress")
        self.ok("submit", "1.1", "Alice", "First build passed")
        self.reject("claim", "1.2", "Bob")
        self.reject("approve", "1.1", "alice", "ok")
        self.ok("return", "1.1", "Bob", "Needs tests")
        self.ok("submit", "1.1", "Alice", "Tests added")
        self.ok("approve", "1.1", "Bob", "Verified")
        self.reject("release", "1.1", "Alice", "no")
        self.assertIn("1.3 |", self.ok("ready"))
        self.reject("claim", "2.1", "Bob")
        raw = self.file.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        text = raw.decode("utf-8-sig")
        self.assertIn("| DONE | Alice | Verified |", text)
        log = text.split("## Activity log")[1]
        self.assertIn("Existing record", log)
        self.assertLess(log.index("First build passed"), log.index("Needs tests"))
        self.assertLess(log.index("Tests added"), log.index("Verified"))

    def test_block_resume_release(self):
        self.ok("claim", "1.1", "Alice")
        self.ok("block", "1.1", "Alice", "Missing art")
        self.reject("claim", "1.2", "Bob")
        self.reject("resume", "1.1", "Bob")
        self.ok("resume", "1.1", "Alice")
        self.ok("release", "1.1", "Alice", "Swap")
        self.ok("claim", "1.2", "Bob")
        self.assertIn("| READY | - | Swap |", self.file.read_text(encoding="utf-8-sig"))

    def test_status(self):
        original = self.file.read_bytes()
        summary = self.ok("status")
        self.assertIn("Phase 1 | 0/3 approved | 2 claimable | 0 blocked", summary)
        self.assertIn("Phase 2 | 0/1 approved | 0 claimable | 0 blocked", summary)
        self.assertEqual(original, self.file.read_bytes())
        ledger = (FIXTURE.replace("Builds | READY | - | -", "Builds | DONE | Alice | OK")
                  .replace("Runs | READY | - | -", "Runs | REVIEW | Bob | OK")
                  .replace("Connects | READY | - | -", "Connects | BLOCKED | Carl | Offline")
                  .replace("\n## Activity log",
                           "| 2.2 | Dev | sim | - | Tick | Runs | ACTIVE | Dee | - |\n"
                           "| 2.3 | Dev | ai | - | Plan | Runs | READY | - | - |\n"
                           "\n## Activity log"))
        self.file.write_text(ledger, encoding="utf-8")
        original = self.file.read_bytes()
        summary = self.ok("status")
        self.assertIn("Phase 1 | 1/3 approved | 0 claimable | 1 blocked", summary)
        self.assertIn("Phase 2 | 0/3 approved | 1 claimable | 0 blocked", summary)
        self.assertIn("Total | 1/6 approved | 1 claimable | 1 blocked | 1 active | 1 in review", summary)
        for held in ("1.2 | REVIEW | Bob", "1.3 | BLOCKED | Carl", "2.2 | ACTIVE | Dee"):
            self.assertIn(held, summary)
        self.assertEqual(original, self.file.read_bytes())

    def test_scope_case(self):
        self.file.write_text(FIXTURE.replace("repo, scene", "repo, SCENE"), encoding="utf-8")
        self.ok("claim", "1.1", "Alice")
        self.assertEqual(self.ok("ready"), "")
        self.reject("claim", "1.2", "Bob")

    def test_bad_ledger(self):
        for old, new in [("1.2 | Test", "1.1 | Test"), ("1.1 | Host", "9.9 | Host"),
                         ("repo, scene | -", "repo, scene | 1.3"),
                         ("repo, scene", "repo, REPO"), ("repo, scene", "repo/path"),
                         ("| 1.3 |", "1.3 |"), ("| 2.1 |", "\n| 2.1 |"),
                         ("| 2.1 | Test | ui | 1.1, 1.2 | Menu | Works | READY | - | - |", ""),
                         ("Connects | READY | -", "Connects | ACTIVE | Alice"),
                         ("| READY | - | - |", "| ACTIVE | Bob | - |"),
                         ("| Smoke test |", "| Broken | row |"), ("## Activity log", "")]:
            with self.subTest(new=new):
                self.file.write_text(FIXTURE.replace(old, new), encoding="utf-8")
                self.reject("check")

    def test_injection(self):
        self.reject("claim", "1.1", "Bob | DONE")
        self.ok("claim", "1.1", "Alice")
        for note in ["| DONE |", "bad\n## Inject", "<script>", "[a](b)", "  ", "a\u2028b"]:
            with self.subTest(note=note):
                self.reject("submit", "1.1", "Alice", note)

    def test_lock(self):
        lock = self.file.with_name(self.file.name + ".lock")
        lock.write_text("PID 123")
        self.assertIn("stale", self.reject("claim", "1.1", "Alice"))
        self.assertTrue(lock.exists())

    def test_parallel_claim(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda name: self.run_cli("claim", "1.1", name),
                                    ["Alice", "Bob"]))
        self.assertEqual(sorted(r.returncode for r in results), [0, 1])
        self.ok("check")
        self.assertEqual(self.file.read_text(encoding="utf-8-sig").count("claim 1.1"), 1)
        self.assertEqual(list(self.file.parent.iterdir()), [self.file])


if __name__ == "__main__":
    unittest.main(verbosity=2)
