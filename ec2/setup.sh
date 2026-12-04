#!/usr/bin/env bash
# EC2 (Ubuntu 22.04 / 24.04) で text-to-voice-to-movie を動かすための初期設定。
# 何度実行しても同じ状態になる (冪等) ように作っています。
#
# 使い方 (リポジトリのルートで):
#   bash ec2/setup.sh          # CPU インスタンス
#   bash ec2/setup.sh --gpu    # GPU インスタンス (NVIDIA ドライバ導入済みの AMI)
#
# やること:
#   1. ffmpeg / 日本語フォント / Docker をインストール
#   2. uv をインストールして Python の依存関係を同期
#   3. (--gpu) faster-whisper が使う CUDA ライブラリ (cuBLAS / cuDNN 9) を追加
#   4. VOICEVOX エンジンを Docker で起動 (再起動後も自動で立ち上がる)
set -euo pipefail

VOICEVOX_IMAGE="${VOICEVOX_IMAGE:-voicevox/voicevox_engine:cpu-latest}"
VOICEVOX_PORT="${VOICEVOX_PORT:-50021}"
VOICEVOX_NAME="voicevox"

usage() { sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; }
log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m[エラー] %s\033[0m\n' "$*" >&2; exit 1; }

GPU=0
for arg in "$@"; do
  case "$arg" in
    --gpu) GPU=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "不明なオプション: $arg" ;;
  esac
done

cd "$(dirname "$0")/.."
[ -f pipeline.py ] || die "リポジトリのルートが見つかりません"

if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi

if [ -r /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  [ "${ID:-}" = "ubuntu" ] || echo "[注意] Ubuntu 以外 (${PRETTY_NAME:-不明}) では動作確認していません"
fi

log "システムパッケージをインストール (ffmpeg / 日本語フォント)"
export DEBIAN_FRONTEND=noninteractive
$SUDO apt-get update -q
$SUDO apt-get install -y -q ffmpeg fonts-noto-cjk curl ca-certificates git

# Deep Learning AMI などは docker-ce が入っているので、無いときだけ入れる
if ! command -v docker >/dev/null 2>&1; then
  log "Docker をインストール"
  $SUDO apt-get install -y -q docker.io
fi
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  $SUDO systemctl enable --now docker
fi
if [ -n "$SUDO" ] && ! id -nG | grep -qw docker; then
  # 次回ログイン以降は sudo なしで docker を使えるようにする
  $SUDO usermod -aG docker "$USER" || true
fi

log "uv をインストールして依存関係を同期"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
uv sync

if [ "$GPU" -eq 1 ]; then
  log "GPU 用の CUDA ライブラリを追加 (cuBLAS / cuDNN 9)"
  command -v nvidia-smi >/dev/null 2>&1 \
    || die "nvidia-smi がありません。NVIDIA ドライバ入りの AMI (Deep Learning Base AMI など) を使ってください"
  nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
  # faster-whisper (ctranslate2 4.x) は CUDA 12 + cuDNN 9 を使う。
  # pyproject には入れず venv に直接追加する (ローカル環境を重くしないため)
  uv pip install nvidia-cublas-cu12 'nvidia-cudnn-cu12==9.*'
fi

log "VOICEVOX エンジンを起動 ($VOICEVOX_IMAGE)"
if $SUDO docker ps -a --format '{{.Names}}' | grep -qx "$VOICEVOX_NAME"; then
  $SUDO docker start "$VOICEVOX_NAME" >/dev/null
else
  $SUDO docker run -d --name "$VOICEVOX_NAME" --restart unless-stopped \
    -p "127.0.0.1:${VOICEVOX_PORT}:50021" "$VOICEVOX_IMAGE" >/dev/null
fi

printf '起動待ち'
for _ in $(seq 1 90); do
  if curl -fs "http://127.0.0.1:${VOICEVOX_PORT}/version" >/dev/null 2>&1; then
    printf ' OK (VOICEVOX %s)\n' "$(curl -fs "http://127.0.0.1:${VOICEVOX_PORT}/version")"
    break
  fi
  printf '.'; sleep 2
done
curl -fs "http://127.0.0.1:${VOICEVOX_PORT}/version" >/dev/null 2>&1 \
  || die "VOICEVOX が起動しません。'sudo docker logs $VOICEVOX_NAME' を確認してください"

log "準備完了"
cat <<EOF
次のコマンドで動画を作成できます:

  export PIXABAY_API_KEY=...        # Pixabay から背景を取るとき (--background を使うなら不要)
  bash ec2/run.sh                   # pipeline.py と同じ引数を渡せます
  bash ec2/run.sh --background background.jpg

長時間かかるので tmux の中で実行するのがおすすめです (切断しても止まりません)。
EOF
