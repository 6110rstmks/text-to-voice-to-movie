#!/usr/bin/env python3
"""② cues_debug.json -> telop.srt

使い方:
  uv run python make_srt.py --out out
"""
import argparse
import json
import sys
from pathlib import Path


def fail(msg, code=1):
    print(f"[エラー] {msg}", file=sys.stderr)
    sys.exit(code)


def srt_time(t):
    ms = int(round(max(t, 0.0) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def load_cues(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"JSONの形式が不正です: {path} ({e})")
    except (UnicodeDecodeError, OSError) as e:
        fail(f"JSONを読み込めません: {path} ({e})")

    cues = data.get("cues") if isinstance(data, dict) else data  # 旧形式(配列)も許容
    if not isinstance(cues, list) or not cues:
        fail("JSONの形式が不正です: 'cues' が空、または配列ではありません。")
    result = []
    for i, c in enumerate(cues, 1):
        try:
            st, en, text = float(c["start"]), float(c["end"]), str(c["text"])
        except (KeyError, TypeError, ValueError):
            fail(f"JSONの形式が不正です: {i}番目のテロップに start/end/text が正しくありません。")
        if en < st:
            fail(f"JSONの形式が不正です: {i}番目のテロップで end < start です。")
        result.append((st, en, text))
    return result


def main():
    ap = argparse.ArgumentParser(description="cues_debug.json から SRT を生成")
    ap.add_argument("--out", default="out", help="入出力フォルダ (default: out)")
    args = ap.parse_args()

    out_dir = Path(args.out)
    json_path = out_dir / "cues_debug.json"
    if not json_path.is_file():
        fail(f"入力ファイルが存在しません: {json_path} (先に make_cues.py を実行してください)")

    cues = load_cues(json_path)
    blocks = [f"{i}\n{srt_time(st)} --> {srt_time(en)}\n{text}\n"
              for i, (st, en, text) in enumerate(cues, 1)]
    srt_path = out_dir / "telop.srt"
    srt_path.write_text("\n".join(blocks), encoding="utf-8")
    print(f"SRTを出力: {srt_path} ({len(cues)}件)")


if __name__ == "__main__":
    main()
