"""標準ライブラリだけで動く軽量DAGランナー

- 依存関係 (deps) に従ってトポロジカル順に実行し、依存のないタスクは並列実行する
- 出力ファイルが入力より新しければスキップする (make と同じ考え方)
- いずれかのタスクが失敗したら新規タスクの投入を止め、実行中のものを待って終了する
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Callable, Iterable, Sequence

PathList = Callable[[], Iterable[Path]]


@dataclass
class Task:
    name: str
    cmd: Sequence[str]
    deps: Sequence[str] = ()
    inputs: PathList = lambda: ()          # 実行時に評価する入力ファイル
    outputs: Sequence[Path] = ()           # このタスクが作るファイル
    cwd: Path | None = None
    description: str = ""
    done: Callable[[], bool] | None = None  # 独自の完了判定 (指定時は鮮度判定より優先)


class DagError(Exception):
    pass


@dataclass
class Result:
    status: dict[str, str] = field(default_factory=dict)  # name -> ok/skip/fail/cancel

    @property
    def ok(self) -> bool:
        return all(s in ("ok", "skip") for s in self.status.values())


class Dag:
    def __init__(self, tasks: Iterable[Task]):
        self.tasks: dict[str, Task] = {}
        for t in tasks:
            if t.name in self.tasks:
                raise DagError(f"タスク名が重複しています: {t.name}")
            self.tasks[t.name] = t
        for t in self.tasks.values():
            for d in t.deps:
                if d not in self.tasks:
                    raise DagError(f"{t.name} の依存先 {d} が存在しません")
        try:
            self.order = list(TopologicalSorter(self._graph(self.tasks)).static_order())
        except CycleError as e:
            raise DagError(f"依存関係が循環しています: {e.args[1]}") from e

    @staticmethod
    def _graph(tasks):
        return {n: set(t.deps) for n, t in tasks.items()}

    # ---- 対象タスクの選択 ----
    def ancestors(self, names: Iterable[str]) -> set[str]:
        seen, stack = set(), list(names)
        while stack:
            n = stack.pop()
            if n not in self.tasks:
                raise DagError(f"不明なタスク: {n}")
            if n not in seen:
                seen.add(n)
                stack.extend(self.tasks[n].deps)
        return seen

    def descendants(self, names: Iterable[str]) -> set[str]:
        names = set(names)
        for n in names:
            if n not in self.tasks:
                raise DagError(f"不明なタスク: {n}")
        result = set(names)
        for n in self.order:  # トポロジカル順なので1パスで伝播できる
            if any(d in result for d in self.tasks[n].deps):
                result.add(n)
        return result

    # ---- 鮮度判定 ----
    def is_up_to_date(self, task: Task) -> bool:
        if task.done is not None:
            return task.done()
        if not task.outputs:
            return False
        outs = [Path(p) for p in task.outputs]
        if not all(p.exists() for p in outs):
            return False
        oldest_out = min(p.stat().st_mtime for p in outs)
        ins = [Path(p) for p in task.inputs()]
        for d in task.deps:
            ins.extend(Path(p) for p in self.tasks[d].outputs)
        return all(p.exists() and p.stat().st_mtime <= oldest_out for p in ins)

    # ---- 実行 ----
    def run(self, targets: Iterable[str] | None = None, force: Iterable[str] = (),
            jobs: int = 2, dry_run: bool = False, log=print) -> Result:
        selected = self.ancestors(targets) if targets else set(self.tasks)
        forced = self.descendants(force) & selected if force else set()
        sub = {n: self.tasks[n] for n in selected}
        sorter = TopologicalSorter({n: set(t.deps) & selected for n, t in sub.items()})
        sorter.prepare()

        result = Result()
        rebuilt: set[str] = set()  # 実行された(=出力が新しくなった)タスク
        print_lock = threading.Lock()
        failed = False

        def say(msg):
            with print_lock:
                log(msg)

        def execute(task: Task) -> str:
            say(f"▶ [{task.name}] 開始: {' '.join(map(str, task.cmd))}")
            start = time.monotonic()
            proc = subprocess.Popen(
                list(map(str, task.cmd)), cwd=task.cwd, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                bufsize=1)
            assert proc.stdout is not None
            for line in proc.stdout:
                say(f"  [{task.name}] {line.rstrip()}")
            code = proc.wait()
            sec = time.monotonic() - start
            if code != 0:
                say(f"✗ [{task.name}] 失敗 (終了コード {code}, {sec:.1f}秒)")
                return "fail"
            missing = [str(p) for p in task.outputs if not Path(p).exists()]
            if missing:
                say(f"✗ [{task.name}] 出力が作られていません: {', '.join(missing)}")
                return "fail"
            say(f"✓ [{task.name}] 完了 ({sec:.1f}秒)")
            return "ok"

        with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
            running = {}
            while sorter.is_active():
                if not failed:
                    for name in sorter.get_ready():
                        task = sub[name]
                        need = (name in forced
                                or any(d in rebuilt for d in task.deps)
                                or not self.is_up_to_date(task))
                        if not need:
                            say(f"- [{name}] 最新のためスキップ")
                            result.status[name] = "skip"
                            sorter.done(name)
                            continue
                        if dry_run:
                            say(f"(dry-run) [{name}] {' '.join(map(str, task.cmd))}")
                            result.status[name] = "ok"
                            rebuilt.add(name)
                            sorter.done(name)
                            continue
                        running[pool.submit(execute, task)] = name
                if not running:
                    if failed or not sorter.is_active():
                        break
                    continue  # スキップしたことで新たに ready になったタスクがある
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for fut in finished:
                    name = running.pop(fut)
                    try:
                        status = fut.result()
                    except Exception as e:  # コマンドが見つからない等
                        say(f"✗ [{name}] 起動できませんでした: {e}")
                        status = "fail"
                    result.status[name] = status
                    if status == "ok":
                        rebuilt.add(name)
                        sorter.done(name)
                    else:
                        failed = True
                if failed and not running:
                    break

        for n in sub:
            result.status.setdefault(n, "cancel")
        return result


def print_summary(dag: Dag, result: Result, log=print):
    marks = {"ok": "✓ 実行", "skip": "- スキップ", "fail": "✗ 失敗", "cancel": "· 未実行"}
    log("\n===== 実行結果 =====")
    for n in dag.order:
        if n in result.status:
            log(f"  {marks[result.status[n]]:<8} {n}")


def python_cmd(script: Path, *args) -> list[str]:
    return [sys.executable, str(script), *map(str, args)]
