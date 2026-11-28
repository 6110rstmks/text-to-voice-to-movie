#!/usr/bin/env python3
"""① 台本 + 音声 -> cues_debug.json (各テロップの開始/終了時刻)

使い方:
  uv run python make_cues.py --script script.txt --audio narration.wav --out out
"""
import argparse
import difflib
import json
import math
import re
import sys
import unicodedata
from pathlib import Path


def fail(msg, code=1):
    print(f"[エラー] {msg}", file=sys.stderr)
    sys.exit(code)


# ---------- 台本の読み込みと分割 ----------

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
    final = []
    for piece in out:  # それでも長いものは等分する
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
        for s in re.findall(r"[^。！？!?]+[。！？!?]?[」』）)]*", para):
            s = s.strip()
            if s:
                lines.extend(chunk_sentence(s, max_chars))
    return lines


# ---------- 文字の正規化 ----------

def norm_chars(s):
    """記号・空白を除き、NFKC正規化した文字のリストを返す"""
    out = []
    for ch in s:
        for c in unicodedata.normalize("NFKC", ch).lower():
            if re.match(r"\w", c) and c != "_":
                out.append(c)
    return out


# ---------- 文字起こし ----------

def transcribe(audio, model_size, device):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        fail("faster-whisper がインストールされていません。`uv sync` を実行してください。")

    compute = "int8" if device == "cpu" else "float16"
    print(f"Whisperモデル読み込み中: {model_size} ({device})", flush=True)
    try:
        model = WhisperModel(model_size, device=device, compute_type=compute)
    except Exception as e:
        fail(f"Whisperモデルの読み込みに失敗しました: {e}")

    try:
        segments, info = model.transcribe(
            str(audio), language="ja", word_timestamps=True, beam_size=5
        )
    except Exception as e:
        fail(f"音声ファイルを読み込めません: {audio} ({e})")

    duration = info.duration
    print(f"音声の長さ: {duration:.1f}秒", flush=True)

    chars, last_percent = [], -1
    try:
        for seg in segments:
            percent = min(int(seg.end / duration * 100), 100) if duration else 0
            if percent // 10 > last_percent // 10:
                print(f"[進捗] {percent}% ({seg.end:.1f}秒 / {duration:.1f}秒)", flush=True)
                last_percent = percent
            for w in (seg.words or []):
                word = w.word
                n = max(len(word), 1)
                d = w.end - w.start
                for i, ch in enumerate(word):
                    chars.append((ch, w.start + d * i / n, w.start + d * (i + 1) / n))
    except Exception as e:
        fail(f"文字起こし中にエラーが発生しました: {e}")

    print("[完了] 文字起こし 100%", flush=True)
    if not chars:
        fail("音声から文字を認識できませんでした。")
    return chars, duration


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
    if audio_dur:
        cues[-1][1] = max(min(cues[-1][1], audio_dur), cues[-1][0])
    return cues, ratio


def main():
    ap = argparse.ArgumentParser(description="台本+音声からテロップのタイミングJSONを生成")
    ap.add_argument("--script", required=True, help="台本テキストファイル")
    ap.add_argument("--audio", required=True, help="音声ファイル")
    ap.add_argument("--out", default="out", help="出力先フォルダ (default: out)")
    ap.add_argument("--max-chars", type=int, default=24, help="テロップ最大文字数")
    ap.add_argument("--model", default="large-v3", help="Whisperモデル")
    ap.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
    args = ap.parse_args()

    script, audio = Path(args.script), Path(args.audio)
    if not script.is_file():
        fail(f"台本ファイルが存在しません: {script}")
    if not audio.is_file():
        fail(f"音声ファイルが存在しません: {audio}")
    if args.max_chars < 1:
        fail("--max-chars は1以上を指定してください。")

    try:
        text = script.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as e:
        fail(f"台本を読み込めません (UTF-8で保存してください): {e}")

    lines = split_lines(text, args.max_chars)
    if not lines:
        fail("台本が空です。")
    print(f"テロップ数: {len(lines)}")

    tchars, dur = transcribe(audio, args.model, args.device)
    cues, ratio = align(lines, tchars, dur)
    print(f"台本と音声の一致率: {ratio:.1%}")
    if ratio < 0.8:
        print("警告: 一致率が低いです。台本と音声が合っているか確認してください。")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "cues_debug.json"
    data = {
        "audio_duration": round(dur, 3),
        "match_ratio": round(ratio, 4),
        "cues": [{"start": round(a, 3), "end": round(b, 3), "text": t} for a, b, t in cues],
    }
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"JSONを出力: {out_path}")


if __name__ == "__main__":
    main()
