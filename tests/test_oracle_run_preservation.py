import runpy
import tempfile
import unittest
from pathlib import Path


class RunPreservation(unittest.TestCase):
    def test_oracle_queue(self):
        api = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/agent_delete.py"))
        check = api["refuse_trash_target"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            queue = root / "QUEUE.md"
            runs = root / "scratch"
            check.__globals__.update(ORACLE_RUNS=runs, ORACLE_QUEUE=queue)
            folder = runs / "agy-queue483-20261213"
            self.assertTrue(check(folder))
            for decision, status in (("PLANNED", "PARTIAL"), ("PLANNED", "READY"),
                                     ("FIX-READY", "READY"), ("MERGED", "RUNNING")):
                queue.write_text(f"| 483 | task | source | {decision} | gemini | {status} |\n")
                self.assertTrue(check(folder / "REPORT.md"))
                self.assertTrue(check(runs / "astra-queue483-20261213T164159Z"))
                self.assertIsNone(check(root / folder.name))
                self.assertIsNone(check(runs / "other"))
            queue.write_text("| 483 | task | source | MERGED | gemini | PARTIAL |\n")
            self.assertIsNone(check(folder))
            self.assertTrue(check(runs))


if __name__ == "__main__":
    unittest.main()
