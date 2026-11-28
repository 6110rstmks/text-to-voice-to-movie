# text-to-voice-to-movie

## セットアップ

[uv](https://docs.astral.sh/uv/) と Python 3.10 以上をインストールし、リポジトリのルートで依存関係を同期します。

```bash
uv sync
```

## 使い方

### 台本から音声を作成

VOICEVOXを起動してから実行します。

```bash
uv run python main.py script.txt -o narration.wav
```

### 音声にテロップを付ける

```bash
uv run python make_telop_video.py --script script.txt --audio narration.wav --out out
```

`--video` を指定すると動画も作成します。動画出力には `ffmpeg` が別途必要です。

```bash
uv run python make_telop_video.py --script script.txt --audio narration.wav --out out --video --bg bg.jpg
```

## テスト

`make_*.py` のユニットテストは、VOICEVOXやFFmpegを起動せずに実行できます。

```bash
uv run python -m unittest discover -s tests -v
```
