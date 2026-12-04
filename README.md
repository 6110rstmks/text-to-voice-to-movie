1. claude 台本作成
2. 台本から音声を生成する(make_voice_from_text.py)


3. pyとかから動画をapi経由でダウンロード
4. バッググラウンド動画の作成 merge


5. 2と4を合体させて最終動画を作成(make_telop_video.py)

```
       ┌──→ 1 ──→ 2 ──┐
開始 ──┤               ├──→ 5
       └──→ 3 ──→ 4 ──┘
```

# text-to-voice-to-movie

## DAGで一括実行 (pipeline.py)

上の 2〜5 を依存関係どおりに実行します。依存のない枝（音声系と背景系）は並列で実行され、出力が入力より新しい工程は自動でスキップされます。

```
voice ──→ cues ──→ srt ──┐
                         ├──→ video (out/telop_video.mp4)
download ──→ background ─┘
```

```bash
uv run python pipeline.py --list              # タスク一覧と状態（最新 / 要実行）
uv run python pipeline.py --dry-run           # 何が実行されるか確認
uv run python pipeline.py                     # 全部実行
uv run python pipeline.py srt                 # srt とその上流だけ実行
uv run python pipeline.py --force cues        # cues 以降を強制再実行
uv run python pipeline.py --background background.jpg  # 背景を指定（download/background は省略）
```

- 事前に VOICEVOX を起動し、背景をダウンロードする場合は `PIXABAY_API_KEY` を設定してください。
- `pixabay_videos/` に mp4 がすでにあれば download はスキップされます（`--force download` で取り直し）。
- フォントサイズなどの引数を変えた場合は自動では検知しないので、`--force video` のように指定してください。
- 途中で失敗しても、再実行すると完了済みの工程はスキップされます。

## EC2 で実行する

ローカルのメモリや処理時間が足りない場合は、EC2 上で実行できます。手順は [ec2/README.md](ec2/README.md) を参照してください。

## セットアップ

[uv](https://docs.astral.sh/uv/) と Python 3.10 以上をインストールし、リポジトリのルートで依存関係を同期します。

```bash
uv sync
```

## 使い方・実行順

台本から音声付き動画を作る場合は、次の順で実行します。

1. VOICEVOXを起動します。
2. 台本から音声を作成します。
3. 音声と台本からテロップ・動画を作成します。

### 1. 台本から音声を作成

```bash
uv run python make_voice_from_text.py script.txt -o narration.wav
```

### 2. テロップ・動画を作成

`main.py` が以下の3工程を順番に実行します。

1. `make_cues.py` — 音声を文字起こしし、台本と照合して字幕のタイミングを作成
2. `make_srt.py` — タイミング情報から `telop.srt` を作成
3. `make_video.py` — 音声と字幕から `telop_video.mp4` を作成

```bash
# 背景画像を使う場合
uv run python main.py --script script.txt --audio narration.wav --out out --background background.jpg

# 背景動画を使う場合
uv run python main.py --script script.txt --audio narration.wav --out out --background background.mp4
```

`--background` には背景画像（例: `background.jpg`）または背景動画（例: `background.mp4`）を指定できます。背景動画は音声の長さに合わせて繰り返され、出力音声にはナレーションが使われます。背景を指定しない場合は単色背景になります。動画出力には `ffmpeg` が別途必要です。

すでに音声ファイルがある場合は、手順2から実行できます。工程を個別に実行する場合も、`make_cues.py` → `make_srt.py` → `make_video.py` の順です。

## テスト

`make_*.py` のユニットテストは、VOICEVOXやFFmpegを起動せずに実行できます。

```bash
uv run python -m unittest discover -s tests -v
```
