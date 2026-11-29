#!/usr/bin/env python3
"""フォルダ内の動画(mp4)を1本に連結するスクリプト。

前提: ffmpeg がインストールされ、PATHが通っていること。
    Mac:     brew install ffmpeg
    Ubuntu:  sudo apt install ffmpeg
    Windows: winget install ffmpeg

動画ごとに解像度・フレームレートが違っても大丈夫なように、
全クリップを同じ解像度/fpsに揃えて(再エンコード)から連結します。
音声は付けません(Pixabayの素材動画は基本的に無音のため)。

使用例:
    python concat_videos.py pixabay_videos
    python concat_videos.py pixabay_videos -o merged.mp4 --size 1920x1080 --fps 30
    python concat_videos.py pixabay_videos --shuffle --limit 10
"""
import argparse
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def run(cmd):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        print(r.stderr[-1500:], file=sys.stderr)
        sys.exit(f"ffmpegが失敗しました: {' '.join(cmd[:6])} ...")


def normalize(src, dst, w, h, fps, crf):
    """1クリップを指定の解像度/fpsに揃える(余白は黒、アスペクト比維持)。"""
    vf = (
        f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,"
        f"setsar=1,fps={fps},format=yuv420p"
    )
    run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
        "-vf", vf, "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
        str(dst),
    ])


def main():
    ap = argparse.ArgumentParser(description="動画を1本に連結")
    ap.add_argument("folder", help="動画が入っているフォルダ")
    ap.add_argument("-o", "--output", default="merged.mp4")
    ap.add_argument("--size", default="1920x1080", help="出力解像度 (例: 1920x1080, 1280x720)")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--crf", type=int, default=20, help="画質(小さいほど高画質。18-23が目安)")
    ap.add_argument("--shuffle", action="store_true", help="順番をランダムにする")
    ap.add_argument("--limit", type=int, default=0, help="先頭からN本だけ使う(0=全部)")
    args = ap.parse_args()

    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg が見つかりません。インストールしてください。")

    try:
        w, h = (int(x) for x in args.size.lower().split("x"))
    except ValueError:
        sys.exit("--size は 1920x1080 の形式で指定してください。")

    folder = Path(args.folder)
    files = sorted(folder.glob("*.mp4"))
    # 出力ファイルがフォルダ内にある場合は除外
    out_path = Path(args.output).resolve()
    files = [f for f in files if f.resolve() != out_path]
    if args.shuffle:
        random.shuffle(files)
    if args.limit:
        files = files[: args.limit]
    if not files:
        sys.exit(f"{folder} にmp4が見つかりません。")

    print(f"{len(files)}本を連結します -> {out_path} ({w}x{h}, {args.fps}fps)")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        list_file = tmp / "list.txt"
        lines = []
        for i, f in enumerate(files, 1):
            norm = tmp / f"{i:05d}.mp4"
            print(f"[{i}/{len(files)}] {f.name}")
            normalize(f, norm, w, h, args.fps, args.crf)
            lines.append(f"file '{norm.as_posix()}'")
        list_file.write_text("\n".join(lines), encoding="utf-8")

        # 全クリップの形式が揃っているので、再エンコードなしで結合できる
        run([
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-c", "copy", "-movflags", "+faststart", str(out_path),
        ])

    print(f"完了: {out_path}")


if __name__ == "__main__":
    main()