#!/usr/bin/env bash
# EC2 上で pipeline.py を実行するラッパー。引数はそのまま pipeline.py に渡します。
#
#   bash ec2/run.sh                       # 全部実行
#   bash ec2/run.sh --background background.jpg   # 背景を指定
#   bash ec2/run.sh --dry-run             # 実行内容の確認だけ
#
# pipeline.py を直接呼ぶのとの違い:
#   - GPU があれば --device cuda を自動で付け、CUDA ライブラリのパスを通す
#     (CPU で動かしたいときは --device cpu を明示)
#   - 実行前に VOICEVOX が起動しているか確認し、止まっていれば起動する
#   - ログを out/logs/ に保存する
set -euo pipefail

cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
VOICEVOX_URL="${VOICEVOX_URL:-http://127.0.0.1:50021}"

args=("$@")
has_arg() {  # "--opt" と "--opt=値" の両方を見つける
  local a
  for a in "${args[@]}"; do
    case "$a" in "$1" | "$1"=*) return 0 ;; esac
  done
  return 1
}

# 確認だけのとき (--list / --dry-run / --help) は VOICEVOX や GPU を触らない
check_only=0
if has_arg --list || has_arg --dry-run || has_arg -h || has_arg --help; then
  check_only=1
fi

# --- GPU -------------------------------------------------------------------
if ! has_arg --device && command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
  args+=(--device cuda)
  echo "[run] GPU を検出したので --device cuda で実行します"
fi
if [ "${#args[@]}" -gt 0 ] && printf '%s\n' "${args[@]}" | grep -qxE '(--device=)?cuda'; then
  # setup.sh --gpu で入れた cuBLAS / cuDNN の場所を faster-whisper に教える
  nv_libs="$(uv run --no-sync python - <<'PY' 2>/dev/null || true
import importlib
paths = []
for name in ("nvidia.cublas.lib", "nvidia.cudnn.lib"):
    try:
        paths.append(list(importlib.import_module(name).__path__)[0])
    except ImportError:
        pass
print(":".join(paths))
PY
)"
  if [ -n "$nv_libs" ]; then
    export LD_LIBRARY_PATH="${nv_libs}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  else
    echo "[run][注意] CUDA ライブラリが見つかりません。'bash ec2/setup.sh --gpu' を実行しましたか?" >&2
  fi
fi

# --- VOICEVOX --------------------------------------------------------------
if [ "$check_only" -eq 0 ] && ! curl -fs "$VOICEVOX_URL/version" >/dev/null 2>&1; then
  echo "[run] VOICEVOX が応答しないので起動します"
  if [ "$(id -u)" -eq 0 ] || id -nG | grep -qw docker; then DOCKER=docker; else DOCKER="sudo docker"; fi
  $DOCKER start voicevox >/dev/null \
    || { echo "[run][エラー] VOICEVOX コンテナがありません。先に 'bash ec2/setup.sh' を実行してください" >&2; exit 1; }
  for _ in $(seq 1 60); do
    curl -fs "$VOICEVOX_URL/version" >/dev/null 2>&1 && break
    sleep 2
  done
fi

# --- 実行 --------------------------------------------------------------------
if [ "$check_only" -eq 1 ]; then
  exec uv run python pipeline.py "${args[@]}"
fi

mkdir -p out/logs
log="out/logs/pipeline-$(date +%Y%m%d-%H%M%S).log"
echo "[run] uv run python pipeline.py ${args[*]}"
echo "[run] ログ: $log"
set +e
uv run python pipeline.py "${args[@]}" 2>&1 | tee "$log"
status=${PIPESTATUS[0]}
set -e
exit "$status"
