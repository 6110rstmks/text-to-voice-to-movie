"""台本 → 完成動画 までをDAGで実行するパイプライン

    voice ──→ cues ──→ srt ──┐
                             ├──→ video
    download ──→ background ─┘

  voice       make_voice_from_text.py  台本 → <out>/narration.wav (VOICEVOX)
  cues        make_cues.py             音声を文字起こしして字幕タイミングを作成
  srt         make_srt.py              <out>/telop.srt を作成
  download    pixabay_video_dl.py      Pixabayから素材動画を取得 (PIXABAY_API_KEY)
  background  concat_videos.py         素材動画を連結 → <out>/merged.mp4
  video       make_video.py            音声+字幕+背景 → <out>/telop_video.mp4

依存のない枝 (voice系 と download系) は並列に実行されます。
出力が入力より新しいタスクは自動的にスキップされます。

使い方:
  uv run python pipeline.py                         # 全部実行
  uv run python pipeline.py --list                  # タスク一覧と状態
  uv run python pipeline.py --dry-run               # 実行されるタスクを確認
  uv run python pipeline.py srt                     # srt とその上流だけ実行
  uv run python pipeline.py --force cues            # cues 以降を強制的に再実行
  uv run python pipeline.py --background background.jpg     # 背景を指定 (download/background は使わない)
  uv run python pipeline.py --font-size 20 --force video
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dag import Dag, DagError, Task, print_summary, python_cmd

HERE = Path(__file__).resolve().parent
BACKGROUND_VIDEO_DIR = HERE / "create_background_video"


def build_tasks(a) -> list[Task]:
    out = Path(a.out)
    script = Path(a.script)
    narration = out / "narration.wav"
    cues_json = out / "cues_debug.json"
    srt = out / "telop.srt"
    final = out / "telop_video.mp4"
    videos_dir = Path(a.videos_dir)

    voice_args = [script, "-o", narration, "--speed", a.speed, "--url", a.voicevox_url]
    if a.dict:
        voice_args += ["--dict", a.dict]

    tasks = [
        Task("voice", python_cmd(HERE / "make_voice_from_text.py", *voice_args),
             inputs=lambda: [script] + ([Path(a.dict)] if a.dict else []),
             outputs=[narration], description="台本 → 音声 (VOICEVOX)"),
        Task("cues", python_cmd(HERE / "make_cues.py", "--script", script,
                                "--audio", narration, "--out", out,
                                "--max-chars", a.max_chars, "--model", a.model,
                                "--device", a.device),
             deps=["voice"], inputs=lambda: [script], outputs=[cues_json],
             description="文字起こし → 字幕タイミング"),
        Task("srt", python_cmd(HERE / "make_srt.py", "--out", out),
             deps=["cues"], outputs=[srt], description="字幕タイミング → SRT"),
    ]

    if a.background:
        background_path = Path(a.background)
        video_deps = ["srt"]
    else:
        background_path = out / "merged.mp4"
        video_deps = ["srt", "background"]
        dl_args = ["--max", a.max_videos, "--quality", a.quality, "-o", videos_dir]
        if a.query:
            dl_args += ["-q", a.query]
        if a.editors_choice:
            dl_args.append("--editors-choice")
        concat_args = [videos_dir, "-o", background_path, "--size", a.resolution]
        if a.shuffle:
            concat_args.append("--shuffle")

        def mp4s():
            return sorted(videos_dir.glob("*.mp4")) if videos_dir.is_dir() else []

        tasks += [
            # 素材がすでにあればダウンロードしない (取り直すときは --force download)
            Task("download", python_cmd(BACKGROUND_VIDEO_DIR / "pixabay_video_dl.py", *dl_args),
                 done=lambda: bool(mp4s()), description="Pixabayから素材動画を取得"),
            Task("background", python_cmd(BACKGROUND_VIDEO_DIR / "concat_videos.py", *concat_args),
                 deps=["download"], inputs=mp4s, outputs=[background_path],
                 description="素材動画を連結 → 背景動画"),
        ]

    video_args = ["--audio", narration, "--out", out, "--background", background_path, "--font", a.font,
                  "--font-size", a.font_size, "--resolution", a.resolution]
    tasks.append(Task("video", python_cmd(HERE / "make_video.py", *video_args),
                      deps=video_deps, inputs=lambda: [background_path], outputs=[final],
                      description="音声+字幕+背景 → 完成動画"))
    return tasks


def parse_args(argv=None):
    ap = argparse.ArgumentParser(
        description="台本から完成動画までをDAGで実行",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("targets", nargs="*",
                    help="実行したいタスク (上流も含めて実行)。省略時は全部")
    g = ap.add_argument_group("実行制御")
    g.add_argument("--force", nargs="+", default=[], metavar="TASK",
                   help="指定タスクとその下流を強制的に再実行 (all で全部)")
    g.add_argument("-j", "--jobs", type=int, default=2, help="並列数 (default: 2)")
    g.add_argument("--dry-run", action="store_true", help="実行せずに計画だけ表示")
    g.add_argument("--list", action="store_true", help="タスク一覧と状態を表示")

    g = ap.add_argument_group("入出力")
    g.add_argument("--script", default="script.txt", help="台本 (default: script.txt)")
    g.add_argument("--out", default="out", help="出力フォルダ (default: out)")
    g.add_argument("--background", "--bg", metavar="PATH",
                   help="背景画像/動画。指定時は download/background を使わない")

    g = ap.add_argument_group("音声 (voice)")
    g.add_argument("--speed", type=float, default=1.0)
    g.add_argument("--dict", help="読み替え辞書ファイル")
    g.add_argument("--voicevox-url", default="http://127.0.0.1:50021")

    g = ap.add_argument_group("字幕 (cues)")
    g.add_argument("--max-chars", type=int, default=24)
    g.add_argument("--model", default="large-v3")
    g.add_argument("--device", default="cpu", choices=["cpu", "cuda"])

    g = ap.add_argument_group("背景 (download / background)")
    g.add_argument("--videos-dir", default="pixabay_videos")
    g.add_argument("--query", default="", help="Pixabay検索語")
    g.add_argument("--editors-choice", action="store_true")
    g.add_argument("--max-videos", type=int, default=20)
    g.add_argument("--quality", default="medium")
    g.add_argument("--shuffle", action="store_true")

    g = ap.add_argument_group("動画 (video)")
    g.add_argument("--font", default="Noto Sans CJK JP")
    g.add_argument("--font-size", type=int, default=16)
    g.add_argument("--resolution", default="1920x1080")
    return ap, ap.parse_args(argv)


def main(argv=None):
    ap, a = parse_args(argv)
    try:
        dag = Dag(build_tasks(a))
        force = list(dag.tasks) if "all" in a.force else a.force
        if a.list:
            for n in dag.order:
                t = dag.tasks[n]
                state = "最新" if dag.is_up_to_date(t) else "要実行"
                deps = ", ".join(t.deps) or "-"
                print(f"  {n:<11} [{state}] ← {deps:<16} {t.description}")
            return 0
        if not a.background and "PIXABAY_API_KEY" not in os.environ:
            if not dag.tasks["download"].done():
                print("[注意] PIXABAY_API_KEY が未設定です。download が失敗する場合は "
                      "--background で背景を指定してください。", file=sys.stderr)
        result = dag.run(a.targets or None, force=force, jobs=a.jobs, dry_run=a.dry_run)
    except DagError as e:
        ap.error(str(e))
    print_summary(dag, result)
    if not result.ok:
        print("\n失敗したタスクがあります。修正後に再実行すると、完了済みのタスクはスキップされます。",
              file=sys.stderr)
        return 1
    if not a.dry_run:
        print(f"\n完成: {Path(a.out) / 'telop_video.mp4'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
