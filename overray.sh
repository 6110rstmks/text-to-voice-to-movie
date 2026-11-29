
#!/bin/bash

set -e

# 入力動画
VIDEO_A="out/merged.mp4"
VIDEO_B="out/telop_video.mp4"

# 出力動画
OUTPUT="out/完成物.mp4"

# ファイル存在チェック
if [[ ! -f "$VIDEO_A" ]]; then
    echo "エラー: $VIDEO_A が見つかりません"
    exit 1
fi

if [[ ! -f "$VIDEO_B" ]]; then
    echo "エラー: $VIDEO_B が見つかりません"
    exit 1
fi

echo "動画を合成しています..."

ffmpeg -i "$VIDEO_A" -i "$VIDEO_B" \
-filter_complex "[0:v][1:v]overlay=0:0:shortest=1" \
-c:v libx264 \
-crf 23 \
-preset medium \
-c:a aac \
"$OUTPUT"

echo "完了: $OUTPUT"
