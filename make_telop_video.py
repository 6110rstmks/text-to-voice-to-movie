#!/usr/bin/env python3
"""
台本テキスト + 既存の音声ファイル(1本) -> SRT -> テロップ入り動画

仕組み:
  1. 台本をテロップ1枚分(max_chars字以内)に分割
  2. faster-whisper で音声を文字起こし (文字ごとの時刻つき)
  3. 台本の文字列と認識結果を difflib で突き合わせ、台本の各文字に時刻を割り当て
     (認識ミスは台本側の文字を採用するので、テロップは必ず台本どおりになる)
  4. SRT を出力。--video 指定時は ffmpeg でテロップ入り動画まで作る

必要なもの:
  pip install faster-whisper
  ffmpeg (動画を作る場合)

使い方:
  python make_telop_video.py --scenes scenes.json --audio narration.wav --out out --video
  python make_telop_video.py --script script.txt  --audio narration.wav --out out --video --bg bg.jpg
"""
import argparse
import difflib
import json
import math
import re
import subprocess
import unicodedata
from pathlib import Path


# ---------- 台本の読み込みと分割 ----------

def load_text(args):
    if args.script:
        return Path(args.script).read_text(encoding="utf-8")
    data = json.loads(Path(args.scenes).read_text(encoding="utf-8"))
    return "\n".join(s["narration"] for s in data["scenes"])


def chunk_sentence(sentence, max_chars):
    if len(sentence) <= max_chars:
        return [sentence]
    parts = re.findall(r"[^、，,]+[、，,]?", sentence)
    out, cur = [], ""
    for p in parts:
        if cur and len(cur) + len(p) > max_chars:
            out.append(cur)
            cur = p
        else:
            cur += p
    if cur:
        out.append(cur)
    # それでも長いものは等分する
    final = []
    for piece in out:
        if len(piece) <= max_chars:
            final.append(piece)
        else:
            n = math.ceil(len(piece) / max_chars)
            size = math.ceil(len(piece) / n)
            final.extend(piece[i:i + size] for i in range(0, len(piece), size))
    return final


def split_lines(text, max_chars):
    lines = []
    for para in text.splitlines():
        para = para.strip()
        if not para:
            continue
        sentences = re.findall(r"[^。！？!?]+[。！？!?]?[」』）)]*", para)
        for s in sentences:
            s = s.strip()
            if s:
                lines.extend(chunk_sentence(s, max_chars))
    return lines


# ---------- 文字の正規化 ----------

def norm_chars(s):
    """記号・空白を除き、NFKC正規化した文字のリストを返す"""
    out = []
    for ch in s:
        n = unicodedata.normalize("NFKC", ch).lower()
        for c in n:
            if re.match(r"\w", c) and c != "_":
                out.append(c)
    return out


# ---------- 文字起こし ----------


def transcribe(audio, model_size, device):
    from faster_whisper import WhisperModel
    import soundfile as sf

    compute = "int8" if device == "cpu" else "float16"

    print(f"Whisperモデル読み込み中: {model_size}", flush=True)
    model = WhisperModel(
        model_size,
        device=device,
        compute_type=compute
    )

    # 音声ファイルの長さを取得
    with sf.SoundFile(audio) as f:
        audio_duration = len(f) / f.samplerate

    print(f"音声の長さ: {audio_duration:.1f}秒", flush=True)

    segments, info = model.transcribe(
        audio,
        language="ja",
        word_timestamps=True,
        beam_size=5
    )

    chars = []
    last_percent = -1

    for seg in segments:

        # セグメントの終了時刻から進捗率を計算
        percent = min(
            int(seg.end / audio_duration * 100),
            100
        )

        # 10%刻みで表示
        if percent // 10 > last_percent // 10:
            print(
                f"[進捗] {percent}% "
                f"({seg.end:.1f}秒 / {audio_duration:.1f}秒)",
                flush=True
            )
            last_percent = percent

        for w in seg.words:
            word = w.word
            n = max(len(word), 1)
            dur = w.end - w.start

            for i, ch in enumerate(word):
                chars.append((
                    ch,
                    w.start + dur * i / n,
                    w.start + dur * (i + 1) / n
                ))

    print("[完了] 100%", flush=True)

    return chars, info.duration



# ---------- 台本と認識結果の整合 ----------

def interpolate(values):
    """None を前後の既知値で線形補間する"""
    n = len(values)
    known = [i for i, v in enumerate(values) if v is not None]
    if not known:
        return [0.0] * n
    res = list(values)
    for i in range(known[0]):
        res[i] = values[known[0]]
    for i in range(known[-1] + 1, n):
        res[i] = values[known[-1]]
    for a, b in zip(known, known[1:]):
        if b - a > 1:
            for i in range(a + 1, b):
                res[i] = values[a] + (values[b] - values[a]) * (i - a) / (b - a)
    return res


def align(lines, tchars, audio_dur):
    S, S_line = [], []
    for li, line in enumerate(lines):
        for c in norm_chars(line):
            S.append(c)
            S_line.append(li)
    T, T_time = [], []
    for ch, st, en in tchars:
        for c in norm_chars(ch):
            T.append(c)
            T_time.append((st, en))

    sm = difflib.SequenceMatcher(None, S, T, autojunk=False)
    start_t = [None] * len(S)
    end_t = [None] * len(S)
    matched = 0
    for block in sm.get_matching_blocks():
        for k in range(block.size):
            si, ti = block.a + k, block.b + k
            start_t[si], end_t[si] = T_time[ti]
            matched += 1
    ratio = matched / max(len(S), 1)

    start_t = interpolate(start_t)
    end_t = interpolate(end_t)

    # 行ごとに最初の文字の開始 / 最後の文字の終了を取る
    first, last = {}, {}
    for i, li in enumerate(S_line):
        first.setdefault(li, i)
        last[li] = i
    cues = []
    for li, line in enumerate(lines):
        if li in first:
            cues.append([start_t[first[li]], end_t[last[li]], line])
        else:  # 記号だけの行など
            prev_end = cues[-1][1] if cues else 0.0
            cues.append([prev_end, prev_end, line])

    # 後処理: 単調増加・最短表示時間・隙間埋め
    for i, cue in enumerate(cues):
        if i > 0 and cue[0] < cues[i - 1][1]:
            cue[0] = cues[i - 1][1]
        cue[1] = max(cue[1], cue[0] + 0.6)
    for i in range(len(cues) - 1):
        gap = cues[i + 1][0] - cues[i][1]
        if gap < 0.6:
            cues[i][1] = cues[i + 1][0]
        else:
            cues[i][1] = min(cues[i][1] + 0.15, cues[i + 1][0])
    cues[-1][1] = min(cues[-1][1], audio_dur)
    return cues, ratio


# ---------- 出力 ----------

def srt_time(t):
    t = max(t, 0.0)
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(cues, path):
    blocks = []
    for i, (st, en, text) in enumerate(cues, 1):
        blocks.append(f"{i}\n{srt_time(st)} --> {srt_time(en)}\n{text}\n")
    Path(path).write_text("\n".join(blocks), encoding="utf-8")


def make_video(out_dir, audio, srt_name, video_name, bg, font, font_size, resolution):
    w, h = resolution.split("x")
    style = (
        f"FontName={font},FontSize={font_size},Bold=1,"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
        "BorderStyle=1,Outline=1.5,Shadow=0,Alignment=2,MarginV=40"
    )
    sub = f"subtitles={srt_name}:force_style='{style}'"
    if bg:
        inputs = ["-loop", "1", "-i", str(Path(bg).resolve())]
        vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},{sub}"
    else:
        inputs = ["-f", "lavfi", "-i", f"color=c=0x101820:s={w}x{h}:r=30"]
        vf = sub
    cmd = (
        ["ffmpeg", "-y"] + inputs + ["-i", str(Path(audio).resolve())]
        + ["-vf", vf, "-r", "30", "-c:v", "libx264", "-tune", "stillimage",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", video_name]
    )
    # subtitles フィルタのパス問題を避けるため出力フォルダで実行する
    subprocess.run(cmd, check=True, cwd=out_dir)


def main():
    ap = argparse.ArgumentParser()

    src = ap.add_mutually_exclusive_group(required=False)
    src.add_argument("--scenes", help="scenes.json")
    src.add_argument("--script", help="台本のテキストファイル")

    ap.add_argument("--audio", required=True)
    ap.add_argument("--out", default="out")
    ap.add_argument("--max-chars", type=int, default=24)
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--device", default="cpu", choices=["cpu", "cuda"])

    # 実行モード
    ap.add_argument(
        "--mode",
        choices=["all", "video"],
        default="all",
        help="all: 最初から実行 / video: 動画生成だけ実行"
    )

    ap.add_argument("--video", action="store_true")
    ap.add_argument("--bg")
    ap.add_argument("--font", default="Noto Sans CJK JP")
    ap.add_argument("--font-size", type=int, default=16)
    ap.add_argument("--resolution", default="1920x1080")

    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    srt_path = out_dir / "telop.srt"

    # ==================================
    # 動画生成だけ実行するモード
    # ==================================
    if args.mode == "video":

        if not srt_path.exists():
            ap.error(f"SRTファイルがありません: {srt_path}")

        print("既存のSRTを読み込み、動画生成を開始します。")

        make_video(
            out_dir,
            args.audio,
            "telop.srt",
            "telop_video.mp4",
            args.bg,
            args.font,
            args.font_size,
            args.resolution
        )

        print(f"動画を出力: {out_dir / 'telop_video.mp4'}")
        return

    # ==================================
    # 最初から実行するモード
    # ==================================
    if not args.script and not args.scenes:
        ap.error("--mode all では --script または --scenes が必要です")

    text = load_text(args)
    lines = split_lines(text, args.max_chars)

    print(f"テロップ数: {len(lines)}")

    print("文字起こし中...")
    tchars, dur = transcribe(
        args.audio,
        args.model,
        args.device
    )

    cues, ratio = align(lines, tchars, dur)

    print(f"台本と音声の一致率: {ratio:.1%}")

    if ratio < 0.8:
        print("警告: 一致率が低いです。")

    write_srt(cues, srt_path)

    (out_dir / "cues_debug.json").write_text(
        json.dumps(
            [
                {
                    "start": round(a, 2),
                    "end": round(b, 2),
                    "text": t
                }
                for a, b, t in cues
            ],
            ensure_ascii=False,
            indent=1
        ),
        encoding="utf-8"
    )

    print(f"SRTを出力: {srt_path}")

    # 動画生成
    if args.video:
        make_video(
            out_dir,
            args.audio,
            "telop.srt",
            "telop_video.mp4",
            args.bg,
            args.font,
            args.font_size,
            args.resolution
        )

        print(f"動画を出力: {out_dir / 'telop_video.mp4'}")


if __name__ == "__main__":
    main()
