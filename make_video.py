#!/usr/bin/env python3
"""③ narration + telop.srt (+ 背景画像/動画) -> telop_video.mp4

使い方:
  uv run python make_video.py --audio narration.wav --out out [--background background.jpg|background.mp4]
"""
import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

VIDEO_EXTENSIONS = {".avi", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg",
                    ".mpg", ".ts", ".webm"}


def fail(msg, code=1):
    print(f"[エラー] {msg}", file=sys.stderr)
    sys.exit(code)


def build_command(audio, background, font, font_size, resolution):
    w, h = resolution.split("x")
    style = (
        f"FontName={font},FontSize={font_size},Bold=1,"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
        "BorderStyle=1,Outline=1.5,Shadow=0,Alignment=2,MarginV=40"
    )
    sub = f"subtitles=telop.srt:force_style='{style}'"
    if background:
        background_path = Path(background)
        if background_path.suffix.lower() in VIDEO_EXTENSIONS:
            inputs = ["-stream_loop", "-1", "-i", str(background_path.resolve())]
        else:
            inputs = ["-loop", "1", "-framerate", "30", "-i", str(background_path.resolve())]
        vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},{sub}"
    else:
        inputs = ["-f", "lavfi", "-i", f"color=c=0x101820:s={w}x{h}:r=30"]
        vf = sub
    return (
        ["ffmpeg", "-y"] + inputs + ["-i", str(Path(audio).resolve()),
                                      "-map", "0:v:0", "-map", "1:a:0"]
        + ["-vf", vf, "-r", "30", "-c:v", "libx264", "-tune", "stillimage",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
           "-shortest", "telop_video.mp4"]
    )


def main():
    ap = argparse.ArgumentParser(description="SRT・音声・背景から動画を生成")
    ap.add_argument("--audio", required=True, help="音声ファイル")
    ap.add_argument("--out", default="out", help="入出力フォルダ (default: out)")
    ap.add_argument("--background", "--bg", metavar="PATH", help="背景画像または動画 (省略時は単色)")
    ap.add_argument("--font", default="Noto Sans CJK JP")
    ap.add_argument("--font-size", type=int, default=16)
    ap.add_argument("--resolution", default="1920x1080")
    args = ap.parse_args()

    out_dir = Path(args.out)
    if not Path(args.audio).is_file():
        fail(f"音声ファイルが存在しません: {args.audio}")
    if not (out_dir / "telop.srt").is_file():
        fail(f"SRTファイルが存在しません: {out_dir / 'telop.srt'} (先に make_srt.py を実行してください)")
    if args.background and not Path(args.background).is_file():
        fail(f"背景ファイルが存在しません: {args.background}")
    if not re.fullmatch(r"\d+x\d+", args.resolution):
        fail(f"--resolution は 1920x1080 の形式で指定してください: {args.resolution}")
    if shutil.which("ffmpeg") is None:
        fail("FFmpeg がインストールされていません (PATH に ffmpeg が見つかりません)。")

    cmd = build_command(args.audio, args.background, args.font, args.font_size, args.resolution)
    print("動画を生成中...", flush=True)
    # subtitles フィルタのパス問題 (特にWindowsのドライブ文字) を避けるため出力フォルダで実行
    proc = subprocess.run(cmd, cwd=out_dir, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        fail(f"動画生成に失敗しました (ffmpeg 終了コード {proc.returncode}):\n{tail}")
    print(f"動画を出力: {out_dir / 'telop_video.mp4'}")


if __name__ == "__main__":
    main()
