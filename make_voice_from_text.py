
"""
テキスト → 音声ファイル変換ツール(VOICEVOX利用)

使い方:
  1) VOICEVOXを起動しておく(http://127.0.0.1:50021 でエンジンが動く)
  2) uv run python make_voice_from_text.py script.txt -o out.wav --speed 1.1
  3) MP3にしたい場合は --mp3 (ffmpegが必要)

実行例:
  # 今使用しているコマンド
  uv run python make_voice_from_text.py script.txt -o out.wav

  # 話者ID一覧を表示
  python make_voice_from_text.py --list-speakers

  # 基本(script.txt → out.wav)
  python make_voice_from_text.py script.txt

  # 出力ファイル名を指定
  python make_voice_from_text.py script.txt -o story01.wav

  # 少し速めに読む(1.1倍速)
  python make_voice_from_text.py script.txt -o out.wav --speed 1.1

  # 読み間違いを辞書で直す
  python make_voice_from_text.py script.txt -o out.wav --dict dict.txt

  # WAVに加えてMP3も出力
  python make_voice_from_text.py script.txt -o out.wav --mp3

  # 全体の音量を1.2倍にする
  python make_voice_from_text.py script.txt -o out.wav --volume 1.2

  # MP3変換時に音量を上げる
  python make_voice_from_text.py script.txt -o out.wav --mp3-gain 1.5
  python make_voice_from_text.py script.txt -o out.wav --mp3-gain 6dB

  # LUFSを指定して音量を自動統一
  python make_voice_from_text.py script.txt -o out.wav --lufs -14
  python make_voice_from_text.py script.txt -o out.wav --lufs -16

  # LUFSとゲインを併用
  python make_voice_from_text.py script.txt -o out.wav --lufs -14 --mp3-gain 1.2

  # おすすめの組み合わせ
  python make_voice_from_text.py script.txt -o out.wav --speed 1.1 --dict dict.txt --lufs -14

  # 抑揚・音の高さも調整する
  python make_voice_from_text.py script.txt -o out.wav --intonation 1.2 --pitch 0.05

  # 別のPCで動いているVOICEVOXエンジンを使う
  python make_voice_from_text.py script.txt -o out.wav --url http://192.168.1.10:50021


音量の調整:
  - 話者ごと  : 下の VOLUME_MAP を編集
  - 全体一律  : --volume 1.2
  - MP3変換時 : --mp3-gain 1.5 または --mp3-gain 6dB
  - LUFS統一  : --lufs -14 など

台本の書き方:
  ナレーター:ある日、私は会社で理不尽な目にあった。
  上司:お前は本当に使えないな。
  主人公:そうですか。では失礼します。

  (空行を入れると少し長めの間があく)

読み方の修正:
  --dict dict.txt で「漢字=ひらがな」形式のファイルを指定する。

注意:
  VOICEVOXの音声を使った動画は、概要欄などに
  「VOICEVOX:キャラ名」のクレジット表記が必要。
  各キャラの利用規約も確認すること。
"""

import argparse
import io
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import requests


# ---------------------------------------------------------------
# 設定: 名前 → VOICEVOXの話者ID
# ---------------------------------------------------------------

SPEAKER_MAP = {
    "ナレーター": 3,   # ずんだもん(ノーマル)
    "主人公": 2,       # 四国めたん(ノーマル)
    "上司": 13,        # 青山龍星(ノーマル)
}

DEFAULT_SPEAKER = 13


# ---------------------------------------------------------------
# 話者ごとの音量設定
# ---------------------------------------------------------------

VOLUME_MAP = {
    3: 1.0,
    2: 1.0,
    13: 1.3,
}


# ---------------------------------------------------------------
# 音声設定
# ---------------------------------------------------------------

LINE_PAUSE = 0.35
BLANK_PAUSE = 0.9
CHUNK_LIMIT = 100

# loudnorm設定
TRUE_PEAK = -1.5
LOUDNESS_RANGE = 11

SPEAKER_LINE_RE = re.compile(r"^\s*([^:：]{1,20})\s*[:：]\s*(.*)$")


def list_speakers(base_url: str) -> None:
    """VOICEVOXの話者ID一覧を表示する。"""

    r = requests.get(f"{base_url}/speakers", timeout=10)
    r.raise_for_status()

    for sp in r.json():
        for st in sp["styles"]:
            print(f'{st["id"]:>4}  {sp["name"]} / {st["name"]}')


def load_dict(path: str | None) -> list[tuple[str, str]]:
    """読み替え辞書を読み込む。"""

    if not path:
        return []

    pairs = []

    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)

            if k.strip():
                pairs.append((k.strip(), v.strip()))

    # 長い語を先に置換
    return sorted(pairs, key=lambda p: len(p[0]), reverse=True)


def apply_dict(text: str, pairs: list[tuple[str, str]]) -> str:
    """辞書に従って読み方を置換する。"""

    for k, v in pairs:
        text = text.replace(k, v)

    return text


def split_text(text: str, limit: int = CHUNK_LIMIT) -> list[str]:
    """文章を句点・疑問符などで分割する。"""

    sentences = re.findall(r"[^。！？!?]+[。！？!?]?", text)

    chunks = []
    buf = ""

    for s in sentences:
        if buf and len(buf) + len(s) > limit:
            chunks.append(buf)
            buf = ""

        buf += s

    if buf.strip():
        chunks.append(buf)

    return chunks


def synth(
    base_url: str,
    text: str,
    speaker: int,
    speed: float,
    pitch: float,
    intonation: float,
    volume: float = 1.0,
) -> bytes:
    """VOICEVOX APIで音声を合成する。"""

    q = requests.post(
        f"{base_url}/audio_query",
        params={
            "text": text,
            "speaker": speaker,
        },
        timeout=30,
    )

    q.raise_for_status()

    query = q.json()

    query["speedScale"] = speed
    query["pitchScale"] = pitch
    query["intonationScale"] = intonation
    query["volumeScale"] = volume

    r = requests.post(
        f"{base_url}/synthesis",
        params={"speaker": speaker},
        json=query,
        timeout=120,
    )

    r.raise_for_status()

    return r.content


def parse_script(raw: str):
    """
    台本を [(話者ID or None, テキスト)] に変換。

    None は空行(長めの間)。
    """

    items = []

    for line in raw.splitlines():

        if not line.strip():
            items.append((None, ""))
            continue

        m = SPEAKER_LINE_RE.match(line)

        if m and m.group(1).strip() in SPEAKER_MAP:
            items.append(
                (
                    SPEAKER_MAP[m.group(1).strip()],
                    m.group(2).strip(),
                )
            )

        else:
            items.append((DEFAULT_SPEAKER, line.strip()))

    return items


def silence(params, seconds: float) -> bytes:
    """指定秒数の無音データを作成する。"""

    n = int(params.framerate * seconds)

    return b"\x00" * (
        n * params.nchannels * params.sampwidth
    )


def build_audio(
    items,
    base_url,
    speed,
    pitch,
    intonation,
    volume,
    out_path: Path,
):
    """台本から音声を合成してWAVに保存する。"""

    params = None
    frames = bytearray()

    total = sum(
        1 for sp, t in items
        if sp is not None and t
    )

    done = 0

    for speaker, text in items:

        if speaker is None:
            if params:
                frames += silence(params, BLANK_PAUSE)
            continue

        if not text:
            continue

        # 話者別の音量 × 全体の音量
        vol = VOLUME_MAP.get(speaker, 1.0) * volume

        for chunk in split_text(text):

            wav_bytes = synth(
                base_url,
                chunk,
                speaker,
                speed,
                pitch,
                intonation,
                vol,
            )

            with wave.open(io.BytesIO(wav_bytes), "rb") as w:

                if params is None:
                    params = w.getparams()

                frames += w.readframes(w.getnframes())

        if params:
            frames += silence(params, LINE_PAUSE)

        done += 1

        print(
            f"\r合成中... {done}/{total}",
            end="",
            flush=True,
        )

    print()

    if params is None:
        sys.exit("読み上げるテキストがありません。")

    with wave.open(str(out_path), "wb") as w:
        w.setparams(params)
        w.writeframes(bytes(frames))


def to_mp3(
    wav_path: Path,
    gain: str | None = None,
    lufs: float | None = None,
) -> Path:
    """WAVをMP3に変換する。必要に応じて音量調整・LUFS正規化を行う。"""

    if not shutil.which("ffmpeg"):
        sys.exit(
            "ffmpegが見つかりません。"
            "MP3化にはffmpegのインストールが必要です。"
        )

    mp3_path = wav_path.with_suffix(".mp3")

    filters = []

    # 音量ゲイン
    if gain:
        filters.append(f"volume={gain}")

    # LUFS正規化
    if lufs is not None:
        filters.append(
            f"loudnorm=I={lufs}:TP={TRUE_PEAK}:LRA={LOUDNESS_RANGE}"
        )

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(wav_path),
    ]

    if filters:
        cmd += [
            "-af",
            ",".join(filters),
        ]

    cmd += [
        "-codec:a",
        "libmp3lame",
        "-q:a",
        "2",
        str(mp3_path),
    ]

    subprocess.run(
        cmd,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    return mp3_path


def main():

    ap = argparse.ArgumentParser(
        description="テキストから音声ファイルを作成(VOICEVOX)"
    )

    ap.add_argument(
        "script",
        nargs="?",
        help="台本テキストファイル(UTF-8)",
    )

    ap.add_argument(
        "-o",
        "--output",
        default="out.wav",
        help="出力ファイル名(.wav)",
    )

    ap.add_argument(
        "--speed",
        type=float,
        default=1.0,
        help="話速(1.0=標準)",
    )

    ap.add_argument(
        "--pitch",
        type=float,
        default=0.0,
        help="音の高さ(-0.15〜0.15目安)",
    )

    ap.add_argument(
        "--intonation",
        type=float,
        default=1.0,
        help="抑揚(1.0=標準)",
    )

    ap.add_argument(
        "--volume",
        type=float,
        default=1.0,
        help="全体の音量倍率(話者別設定に掛け算)",
    )

    ap.add_argument(
        "--dict",
        help="読み替え辞書ファイル(漢字=ひらがな)",
    )

    ap.add_argument(
        "--mp3",
        action="store_true",
        help="MP3も出力(ffmpeg必要)",
    )

    ap.add_argument(
        "--mp3-gain",
        help="MP3変換時の音量調整(例: 1.5 や 6dB)",
    )

    ap.add_argument(
        "--lufs",
        type=float,
        default=None,
        help="目標LUFSを指定して音量を正規化する(例: -14, -16)。MP3も自動出力",
    )

    ap.add_argument(
        "--url",
        default="http://127.0.0.1:50021",
        help="VOICEVOXエンジンのURL",
    )

    ap.add_argument(
        "--list-speakers",
        action="store_true",
        help="話者ID一覧を表示",
    )

    args = ap.parse_args()

    try:

        if args.list_speakers:
            list_speakers(args.url)
            return

        if not args.script:
            ap.error("台本ファイルを指定してください")

        raw = Path(args.script).read_text(
            encoding="utf-8"
        )

        raw = apply_dict(
            raw,
            load_dict(args.dict),
        )

        items = parse_script(raw)

        out = Path(args.output)

        build_audio(
            items,
            args.url,
            args.speed,
            args.pitch,
            args.intonation,
            args.volume,
            out,
        )

        print(f"保存しました: {out}")

        # MP3出力条件
        if (
            args.mp3
            or args.mp3_gain
            or args.lufs is not None
        ):

            mp3 = to_mp3(
                out,
                gain=args.mp3_gain,
                lufs=args.lufs,
            )

            print(f"保存しました: {mp3}")

    except requests.ConnectionError:

        sys.exit(
            "VOICEVOXに接続できません。"
            "VOICEVOXを起動してから再実行してください。"
        )


if __name__ == "__main__":
    main()
