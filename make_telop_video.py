"""全体処理のオーケストレーター: make_cues -> make_srt -> make_video

全部実行:       uv run python make_telop_video.py --script script.txt --audio narration.wav
※背景動画あり:   uv run python make_telop_video.py --script script.txt --audio narration.wav --background background.mp4

動画だけ再生成: uv run python make_telop_video.py --audio narration.wav --from video --font-size 20
SRTから再実行:  uv run python make_telop_video.py --audio narration.wav --from srt

引数:
  --script PATH       台本ファイル (--from cues のとき必須)
  --audio PATH        音声ファイル (--from cues / video のとき必須)
  --out DIR           出力先ディレクトリ (default: out)
  --from STEP         開始工程: cues / srt / video (default: cues)
  --max-chars N       テロップ1枚あたりの最大文字数 (default: 24)
  --model NAME        Whisperモデル (default: large-v3)
  --device DEVICE     実行デバイス: cpu / cuda (default: cpu)
  --background PATH   背景画像または動画
  --font NAME         フォント名 (default: Noto Sans CJK JP)
  --font-size N       フォントサイズ (default: 16)
  --resolution WxH    動画解像度 (default: 1920x1080)

--from の工程:
  cues   cues -> srt -> video
  srt    srt -> video
  video  video のみ
"""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STEPS = ["cues", "srt", "video"]


def fail(msg):
    print(f"[エラー] {msg}", file=sys.stderr)
    sys.exit(1)


def run(name, args):
    cmd = [sys.executable, str(HERE / f"make_{name}.py")] + args
    print(f"\n===== {name} =====", flush=True)
    if subprocess.run(cmd).returncode != 0:
        fail(f"make_{name}.py が異常終了しました。処理を中止します。")


def main():
    ap = argparse.ArgumentParser(description="台本+音声からテロップ動画を生成")
    ap.add_argument("--script", help="台本ファイル (--from cues のとき必須)")
    ap.add_argument("--audio", help="音声ファイル (cues / video で必須)")
    ap.add_argument("--out", default="out")
    ap.add_argument("--from", dest="start", choices=STEPS, default="cues",
                    help="この工程から実行する (default: cues)")
    ap.add_argument("--max-chars", type=int, default=24)
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
    ap.add_argument("--background", "--bg", metavar="PATH")
    ap.add_argument("--font", default="Noto Sans CJK JP")
    ap.add_argument("--font-size", type=int, default=16)
    ap.add_argument("--resolution", default="1920x1080")
    a = ap.parse_args()

    todo = STEPS[STEPS.index(a.start):]
    if "cues" in todo and not a.script:
        ap.error("--script が必要です")
    if ("cues" in todo or "video" in todo) and not a.audio:
        ap.error("--audio が必要です")

    if "cues" in todo:
        run("cues", ["--script", a.script, "--audio", a.audio, "--out", a.out,
                     "--max-chars", str(a.max_chars), "--model", a.model,
                     "--device", a.device])
    if "srt" in todo:
        run("srt", ["--out", a.out])
    if "video" in todo:
        v = ["--audio", a.audio, "--out", a.out, "--font", a.font,
             "--font-size", str(a.font_size), "--resolution", a.resolution]
        if a.background:
            v += ["--background", a.background]
        run("video", v)

    final = Path(a.out) / "telop_video.mp4"
    if "video" in todo and not final.is_file():
        fail(f"完成動画が見つかりません: {final}")
    print("\n全処理が完了しました。")


if __name__ == "__main__":
    main()
