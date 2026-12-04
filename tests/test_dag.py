import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import pipeline
from dag import Dag, DagError, Task


def touch_cmd(path, sleep=0.0, fail=False):
    code = (f"import time,pathlib; time.sleep({sleep}); "
            + ("raise SystemExit(3)" if fail else f"pathlib.Path({str(path)!r}).write_text('x')"))
    return [sys.executable, "-c", code]


class DagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.logs = []

    def tearDown(self):
        self.tmp.cleanup()

    def p(self, name):
        return self.d / name

    def diamond(self, **kw):
        return Dag([
            Task("a", touch_cmd(self.p("a"), **kw.get("a", {})), outputs=[self.p("a")]),
            Task("b", touch_cmd(self.p("b"), **kw.get("b", {})), outputs=[self.p("b")]),
            Task("c", touch_cmd(self.p("c")), deps=["a", "b"], outputs=[self.p("c")]),
        ])

    def test_cycle_and_unknown_dep_are_rejected(self):
        with self.assertRaises(DagError):
            Dag([Task("a", [], deps=["b"]), Task("b", [], deps=["a"])])
        with self.assertRaises(DagError):
            Dag([Task("a", [], deps=["missing"])])

    def test_runs_all_and_respects_dependencies(self):
        dag = self.diamond()
        result = dag.run(log=self.logs.append)
        self.assertTrue(result.ok)
        self.assertEqual(result.status, {"a": "ok", "b": "ok", "c": "ok"})
        self.assertGreaterEqual(self.p("c").stat().st_mtime, self.p("a").stat().st_mtime)

    def test_independent_tasks_run_in_parallel(self):
        dag = self.diamond(a={"sleep": 0.6}, b={"sleep": 0.6})
        start = time.monotonic()
        self.assertTrue(dag.run(jobs=2, log=self.logs.append).ok)
        self.assertLess(time.monotonic() - start, 1.1)

    def test_up_to_date_tasks_are_skipped_and_stale_ones_rerun(self):
        dag = self.diamond()
        dag.run(log=self.logs.append)
        self.assertEqual(set(dag.run(log=self.logs.append).status.values()), {"skip"})

        past = time.time() - 100
        os.utime(self.p("c"), (past, past))  # c が a/b より古い → c だけ再実行
        self.assertEqual(dag.run(log=self.logs.append).status,
                         {"a": "skip", "b": "skip", "c": "ok"})

    def test_force_reruns_task_and_downstream(self):
        dag = self.diamond()
        dag.run(log=self.logs.append)
        status = dag.run(force=["a"], log=self.logs.append).status
        self.assertEqual(status, {"a": "ok", "b": "skip", "c": "ok"})

    def test_targets_select_upstream_only(self):
        dag = self.diamond()
        status = dag.run(["a"], log=self.logs.append).status
        self.assertEqual(status, {"a": "ok"})
        self.assertFalse(self.p("c").exists())

    def test_failure_cancels_downstream(self):
        dag = self.diamond(a={"fail": True})
        result = dag.run(jobs=1, log=self.logs.append)
        self.assertFalse(result.ok)
        self.assertEqual(result.status["a"], "fail")
        self.assertEqual(result.status["c"], "cancel")
        self.assertFalse(self.p("c").exists())

    def test_missing_output_counts_as_failure(self):
        dag = Dag([Task("a", [sys.executable, "-c", "pass"], outputs=[self.p("a")])])
        self.assertEqual(dag.run(log=self.logs.append).status, {"a": "fail"})


class PipelineTests(unittest.TestCase):
    def tasks(self, *argv):
        _, a = pipeline.parse_args(list(argv))
        return {t.name: t for t in pipeline.build_tasks(a)}

    def test_default_pipeline_shape(self):
        dag = Dag(self.tasks().values())
        self.assertEqual(set(dag.tasks["video"].deps), {"srt", "background"})
        self.assertEqual(dag.tasks["background"].deps, ["download"])
        self.assertEqual(dag.tasks["cues"].deps, ["voice"])
        self.assertIn("out/merged.mp4", " ".join(map(str, dag.tasks["video"].cmd)))

    def test_background_option_drops_download_branch(self):
        tasks = self.tasks("--background", "background.jpg")
        self.assertNotIn("download", tasks)
        self.assertNotIn("background", tasks)
        self.assertEqual(tasks["video"].deps, ["srt"])
        self.assertIn("background.jpg", [str(x) for x in tasks["video"].cmd])

    def test_bg_alias_still_works(self):
        tasks = self.tasks("--bg", "background.jpg")
        self.assertNotIn("download", tasks)
        self.assertIn("--background", [str(x) for x in tasks["video"].cmd])


if __name__ == "__main__":
    unittest.main()
