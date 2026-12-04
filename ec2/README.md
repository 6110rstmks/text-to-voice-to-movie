# EC2 で実行する

ローカルではメモリや処理時間が足りないときに、EC2 上で `pipeline.py` を動かす手順です。

```
[手元]                                  [EC2]
script.txt / background.jpg ── scp ──→  bash ec2/setup.sh   (初回だけ)
                                        bash ec2/run.sh
out/telop_video.mp4 ←──────── scp ────  out/telop_video.mp4
```

## 1. インスタンスを作成

| 用途 | インスタンス | AMI | メモ |
|---|---|---|---|
| **GPU (おすすめ)** | `g4dn.xlarge` (T4 16GB / RAM 16GB) | Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 22.04 または 24.04) | 文字起こしが CPU より大幅に速い |
| CPU | `c7i.2xlarge` (8 vCPU / RAM 16GB) | Ubuntu Server 24.04 LTS | 料金は安いが文字起こしに時間がかかる |

- **ストレージ**: 40GB 以上 (gp3)。VOICEVOX のイメージ・Whisper モデル (large-v3 で約 3GB)・CUDA ライブラリ・動画素材が入ります。
- **セキュリティグループ**: SSH (22) を **自分の IP からのみ** 許可。VOICEVOX のポートは開ける必要はありません (EC2 内の `127.0.0.1` だけで使います)。
- GPU インスタンスを初めて使う場合は、Service Quotas で「Running On-Demand G and VT instances」の上限 (vCPU 数) が 4 以上あるか確認してください。0 だと起動できません。

## 2. セットアップ (初回だけ)

```bash
ssh -i key.pem ubuntu@<EC2のIP>
git clone https://github.com/6110rstmks/text-to-voice-to-movie.git
cd text-to-voice-to-movie
bash ec2/setup.sh --gpu     # CPU インスタンスなら --gpu なし
```

`setup.sh` は次を行います。何度実行しても問題ありません。

1. ffmpeg・日本語フォント (Noto Sans CJK)・Docker をインストール
2. uv をインストールして `uv sync`
3. `--gpu` のとき: faster-whisper 用の cuBLAS / cuDNN 9 を venv に追加
4. VOICEVOX エンジンを Docker で起動 (`--restart unless-stopped` なのでインスタンス再起動後も自動で起動)

## 3. 台本・背景を送る

手元の PC から:

```bash
scp -i key.pem script.txt background.jpg ubuntu@<EC2のIP>:~/text-to-voice-to-movie/
```

## 4. 実行

```bash
tmux new -s movie            # SSH が切れても処理が止まらないように
cd ~/text-to-voice-to-movie
export PIXABAY_API_KEY=...   # Pixabay から背景を取るとき (--background を使うなら不要)

bash ec2/run.sh --dry-run                    # 何が実行されるか確認
bash ec2/run.sh --background background.jpg  # 背景画像を指定して実行
bash ec2/run.sh --query "nature"             # Pixabay の素材を背景にする
```

`ec2/run.sh` には `pipeline.py` と同じ引数を渡せます。`pipeline.py` を直接呼ぶのとの違いは次のとおりです。

- GPU があれば `--device cuda` を自動で付け、CUDA ライブラリのパスを通す (CPU で動かすなら `--device cpu` を指定)
- VOICEVOX が止まっていれば起動する
- ログを `out/logs/` に保存する

tmux から抜けるときは `Ctrl-b d`、戻るときは `tmux attach -t movie` です。

## 5. 完成した動画を取り出す

手元の PC から:

```bash
scp -i key.pem ubuntu@<EC2のIP>:~/text-to-voice-to-movie/out/telop_video.mp4 .
```

## 6. 使い終わったら停止

**インスタンスは起動している間ずっと課金されます。** 使い終わったらコンソールの「インスタンスを停止」で止めてください。停止中は EBS (ストレージ) の料金だけになり、次回は `bash ec2/run.sh` からすぐに再開できます (セットアップのやり直しは不要)。もう使わないなら「終了」で削除します。

## うまくいかないとき

| 症状 | 対処 |
|---|---|
| `permission denied ... docker.sock` | `setup.sh` で docker グループに追加したので、一度ログアウトして入り直す |
| `Could not load library libcudnn...` | `bash ec2/setup.sh --gpu` を実行したか確認。`ec2/run.sh` 経由で実行する |
| VOICEVOX に接続できない | `sudo docker logs voicevox` を確認。`sudo docker restart voicevox` |
| 字幕のフォントが豆腐 (□) になる | `fc-list | grep -i "Noto Sans CJK"` でフォントがあるか確認 |
| メモリ不足で落ちる | `--model medium` か `-j 1` を付ける |
