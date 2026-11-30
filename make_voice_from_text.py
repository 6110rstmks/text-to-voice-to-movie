"""
テキスト → 音声ファイル変換ツール(VOICEVOX利用)

使い方:
  1) VOICEVOXを起動しておく(http://127.0.0.1:50021 でエンジンが動く)
  2) python text_to_speech.py script.txt -o out.wav --speed 1.1
  3) MP3にしたい場合は --mp3 (ffmpegが必要)

実行例:
  # 話者ID一覧を表示(SPEAKER_MAP に登録するIDを調べるとき)
  python make_voice_from_text.py --list-speakers

  # 基本(script.txt → out.wav)
  python make_voice_from_text.py script.txt

  # 出力ファイル名を指定
  python make_voice_from_text.py script.txt -o story01.wav

  # 少し速めに読む(1.1倍速)
  python make_voice_from_text.py script.txt -o out.wav --speed 1.1

  # 読み間違いを辞書で直す(dict.txt: 「田中=たなか」のような行)
  python make_voice_from_text.py script.txt -o out.wav --dict dict.txt

  # WAVに加えてMP3も出力(out.wav と out.mp3 ができる)
  python make_voice_from_text.py script.txt -o out.wav --mp3

  # 全体の音量を1.2倍にする(VOLUME_MAP の値に掛け算)
  python make_voice_from_text.py script.txt -o out.wav --volume 1.2

  # MP3変換時に音量を上げる(倍率 or dB。--mp3は自動で有効)
  python make_voice_from_text.py script.txt -o out.wav --mp3-gain 1.5
  python make_voice_from_text.py script.txt -o out.wav --mp3-gain 6dB

  # 音量を自動で統一(約 -16 LUFS。YouTube向け。--mp3は自動で有効)
  python make_voice_from_text.py script.txt -o out.wav --loudnorm

  # おすすめの組み合わせ(速度・辞書・音量統一をまとめて)
  python make_voice_from_text.py script.txt -o out.wav --speed 1.1 --dict dict.txt --loudnorm

  # 抑揚・音の高さも調整する
  python make_voice_from_text.py script.txt -o out.wav --intonation 1.2 --pitch 0.05

  # 別のPCで動いているVOICEVOXエンジンを使う
  python make_voice_from_text.py script.txt -o out.wav --url http://192.168.1.10:50021

音量の調整:
  - 話者ごと  : 下の VOLUME_MAP を編集(合成時に反映される)
  - 全体一律  : --volume 1.2   (VOLUME_MAP の値にさらに掛け算される)
  - MP3変換時 : --mp3-gain 1.5 または --mp3-gain 6dB
  - 音量の自動統一: --loudnorm (約 -16 LUFS にそろえる。MP3出力時に適用)

台本の書き方:
  ナレーター:ある日、私は会社で理不尽な目にあった。
  上司:お前は本当に使えないな。
  主人公:そうですか。では失礼します。

  (空行を入れると少し長めの間があく)
  「名前:セリフ」の名前は下の SPEAKER_MAP に登録したものだけ話者として扱う。
  登録のない行は、デフォルト話者で読む。

読み方の修正:
  --dict dict.txt で「漢字=ひらがな」形式のファイルを指定すると、
  読み上げ前に置換する(例: 田中=たなか)。

注意:
  VOICEVOXの音声を使った動画は、概要欄などに「VOICEVOX:キャラ名」の
  クレジット表記が必要。各キャラの利用規約も確認すること。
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
# IDは `python text_to_speech.py --list-speakers` で確認できる
# ---------------------------------------------------------------
SPEAKER_MAP = {
    "ナレーター": 3,   # ずんだもん(ノーマル)
    "主人公": 2,       # 四国めたん(ノーマル)
    "上司": 13,        # 青山龍星(ノーマル)
}
DEFAULT_SPEAKER = 13

# 話者ID → 音量の倍率(未登録は1.0)。大きくしすぎると音割れするので1.5程度まで
VOLUME_MAP = {
    3: 1.0,    # ナレーター
    2: 1.0,    # 主人公
    13: 1.3,   # 上司(声を大きく)
}

LINE_PAUSE = 0.35      # セリフ間の間(秒)
BLANK_PAUSE = 0.9      # 空行の間(秒)
CHUNK_LIMIT = 100      # 1回の合成に渡す最大文字数

# loudnorm の目標値(YouTube等向け: -16 LUFS 前後)
LOUDNORM_FILTER = "loudnorm=I=-16:TP=-1.5:LRA=11"

SPEAKER_LINE_RE = re.compile(r"^\s*([^:：]{1,20})\s*[:：]\s*(.*)$")


def list_speakers(base_url: str) -> None:
    r = requests.get(f"{base_url}/speakers", timeout=10)
    r.raise_for_status()
    for sp in r.json():
        for st in sp["styles"]:
            print(f'{st["id"]:>4}  {sp["name"]} / {st["name"]}')


def load_dict(path: str | None) -> list[tuple[str, str]]:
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
    for k, v in pairs:
        text = text.replace(k, v)
    return text


def split_text(text: str, limit: int = CHUNK_LIMIT) -> list[str]:
    sentences = re.findall(r"[^。！？!?]+[。！？!?]?", text)
    chunks, buf = [], ""
    for s in sentences:
        if buf and len(buf) + len(s) > limit:
            chunks.append(buf)
            buf = ""
        buf += s
    if buf.strip():
        chunks.append(buf)
    return chunks


def synth(base_url: str, text: str, speaker: int,
          speed: float, pitch: float, intonation: float,
          volume: float = 1.0) -> bytes:
    q = requests.post(f"{base_url}/audio_query",
                      params={"text": text, "speaker": speaker}, timeout=30)
    q.raise_for_status()
    query = q.json()
    query["speedScale"] = speed
    query["pitchScale"] = pitch
    query["intonationScale"] = intonation
    query["volumeScale"] = volume
    r = requests.post(f"{base_url}/synthesis",
                      params={"speaker": speaker}, json=query, timeout=120)
    r.raise_for_status()
    return r.content


def parse_script(raw: str):
    """台本を [(話者ID or None, テキスト)] に変換。None は空行(長めの間)。"""
    items = []
    for line in raw.splitlines():
        if not line.strip():
            items.append((None, ""))
            continue
        m = SPEAKER_LINE_RE.match(line)
        if m and m.group(1).strip() in SPEAKER_MAP:
            items.append((SPEAKER_MAP[m.group(1).strip()], m.group(2).strip()))
        else:
            items.append((DEFAULT_SPEAKER, line.strip()))
    return items


def silence(params, seconds: float) -> bytes:
    n = int(params.framerate * seconds)
    return b"\x00" * (n * params.nchannels * params.sampwidth)


def build_audio(items, base_url, speed, pitch, intonation, volume,
                out_path: Path):
    params = None
    frames = bytearray()
    total = sum(1 for sp, t in items if sp is not None and t)
    done = 0

    for speaker, text in items:
        if speaker is None:  # 空行
            if params:
                frames += silence(params, BLANK_PAUSE)
            continue
        if not text:
            continue
        # 話者別の音量 × 全体の音量
        vol = VOLUME_MAP.get(speaker, 1.0) * volume
        for chunk in split_text(text):
            wav_bytes = synth(base_url, chunk, speaker,
                              speed, pitch, intonation, vol)
            with wave.open(io.BytesIO(wav_bytes), "rb") as w:
                if params is None:
                    params = w.getparams()
                frames += w.readframes(w.getnframes())
        if params:
            frames += silence(params, LINE_PAUSE)
        done += 1
        print(f"\r合成中... {done}/{total}", end="", flush=True)
    print()

    if params is None:
        sys.exit("読み上げるテキストがありません。")

    with wave.open(str(out_path), "wb") as w:
        w.setparams(params)
        w.writeframes(bytes(frames))


def to_mp3(wav_path: Path, gain: str | None = None,
           loudnorm: bool = False) -> Path:
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpegが見つかりません。MP3化にはffmpegのインストールが必要です。")
    mp3_path = wav_path.with_suffix(".mp3")

    # 音声フィルタを組み立てる(ゲイン調整 → loudnorm の順)
    filters = []
    if gain:
        filters.append(f"volume={gain}")
    if loudnorm:
        filters.append(LOUDNORM_FILTER)

    cmd = ["ffmpeg", "-y", "-i", str(wav_path)]
    if filters:
        cmd += ["-af", ",".join(filters)]
    cmd += ["-codec:a", "libmp3lame", "-q:a", "2", str(mp3_path)]

    subprocess.run(cmd, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return mp3_path


def main():
    ap = argparse.ArgumentParser(description="テキストから音声ファイルを作成(VOICEVOX)")
    ap.add_argument("script", nargs="?", help="台本テキストファイル(UTF-8)")
    ap.add_argument("-o", "--output", default="out.wav", help="出力ファイル名(.wav)")
    ap.add_argument("--speed", type=float, default=1.0, help="話速(1.0=標準)")
    ap.add_argument("--pitch", type=float, default=0.0, help="音の高さ(-0.15〜0.15目安)")
    ap.add_argument("--intonation", type=float, default=1.0, help="抑揚(1.0=標準)")
    ap.add_argument("--volume", type=float, default=1.0,
                    help="全体の音量倍率(1.0=標準。話者別設定VOLUME_MAPに掛け算)")
    ap.add_argument("--dict", help="読み替え辞書ファイル(漢字=ひらがな)")
    ap.add_argument("--mp3", action="store_true", help="MP3も出力(ffmpeg必要)")
    ap.add_argument("--mp3-gain",
                    help="MP3変換時の音量調整(例: 1.5 や 6dB。ffmpegのvolumeフィルタ)")
    ap.add_argument("--loudnorm", action="store_true",
                    help="MP3変換時に音量を自動で統一(約-16 LUFS)。--mp3を自動で有効化")
    ap.add_argument("--url", default="http://127.0.0.1:50021", help="VOICEVOXエンジンのURL")
    ap.add_argument("--list-speakers", action="store_true", help="話者ID一覧を表示")
    args = ap.parse_args()

    try:
        if args.list_speakers:
            list_speakers(args.url)
            return
        if not args.script:
            ap.error("台本ファイルを指定してください")

        raw = Path(args.script).read_text(encoding="utf-8")
        raw = apply_dict(raw, load_dict(args.dict))
        items = parse_script(raw)

        out = Path(args.output)
        build_audio(items, args.url, args.speed, args.pitch,
                    args.intonation, args.volume, out)
        print(f"保存しました: {out}")

        # --mp3-gain / --loudnorm が指定されたらMP3出力も行う
        if args.mp3 or args.mp3_gain or args.loudnorm:
            mp3 = to_mp3(out, gain=args.mp3_gain, loudnorm=args.loudnorm)
            print(f"保存しました: {mp3}")

    except requests.ConnectionError:
        sys.exit("VOICEVOXに接続できません。VOICEVOXを起動してから再実行してください。")


if __name__ == "__main__":
    main()