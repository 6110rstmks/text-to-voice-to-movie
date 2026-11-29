#!/usr/bin/env python3
"""Pixabay 公式APIで動画をダウンロードするスクリプト。

準備:
    pip install requests
    export PIXABAY_API_KEY="あなたのAPIキー"      (Windows: set PIXABAY_API_KEY=...)

使用例:
    # エディターズチョイスの動画を20本(デフォルト)
    python pixabay_video_dl.py --editors-choice

    # 検索語つき、最大50本、画質large、保存先指定
    python pixabay_video_dl.py -q ocean --editors-choice --max 50 --quality large -o videos

注意:
    Pixabay APIの規約では「大量の自動クエリ・系統的な一括ダウンロード」は禁止です。
    そのため --max のデフォルトは20、ダウンロード間に待機を入れています。
    上限を大きく上げる場合は、Pixabayに相談(API上限緩和の申請)してください。
"""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import requests

API_URL = "https://pixabay.com/api/videos/"
CACHE_TTL = 24 * 60 * 60  # 規約: 検索結果は24時間キャッシュする
QUALITIES = ["large", "medium", "small", "tiny"]


def search(params, cache_dir):
    """検索APIを呼ぶ(24時間キャッシュ付き)。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_key = {k: v for k, v in params.items() if k != "key"}
    name = hashlib.md5(json.dumps(cache_key, sort_keys=True).encode()).hexdigest()
    cache_file = cache_dir / f"{name}.json"

    if cache_file.exists() and time.time() - cache_file.stat().st_mtime < CACHE_TTL:
        return json.loads(cache_file.read_text(encoding="utf-8"))

    r = requests.get(API_URL, params=params, timeout=30)
    if r.status_code == 429:
        wait = int(r.headers.get("X-RateLimit-Reset", "60"))
        print(f"レート制限。{wait}秒待機します...")
        time.sleep(wait + 1)
        r = requests.get(API_URL, params=params, timeout=30)
    r.raise_for_status()
    data = r.json()
    cache_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def pick_url(video, quality):
    """希望画質のURLを返す。無ければ下の画質にフォールバック。"""
    start = QUALITIES.index(quality)
    for q in QUALITIES[start:]:
        info = video["videos"].get(q) or {}
        if info.get("url"):
            return q, info["url"]
    return None, None


def download(url, dest):
    tmp = dest.with_suffix(dest.suffix + ".part")
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                f.write(chunk)
    tmp.rename(dest)


def main():
    ap = argparse.ArgumentParser(description="Pixabay動画ダウンローダー")
    ap.add_argument("-q", "--query", default="", help="検索語(省略可)")
    ap.add_argument("--editors-choice", action="store_true", help="エディターズチョイスのみ")
    ap.add_argument("--order", choices=["popular", "latest"], default="popular")
    ap.add_argument("--category", default=None)
    ap.add_argument("--video-type", choices=["all", "film", "animation"], default="all")
    ap.add_argument("--min-width", type=int, default=0)
    ap.add_argument("--quality", choices=QUALITIES, default="medium")
    ap.add_argument("--max", type=int, default=20, help="最大ダウンロード本数(デフォルト20)")
    ap.add_argument("--delay", type=float, default=2.0, help="1本ごとの待機秒数")
    ap.add_argument("-o", "--out", default="pixabay_videos")
    args = ap.parse_args()

    key = os.environ.get("PIXABAY_API_KEY")
    if not key:
        sys.exit("環境変数 PIXABAY_API_KEY を設定してください。")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cache_dir = out / ".cache"
    meta_file = out / "metadata.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}

    per_page = min(max(args.max, 3), 200)
    params = {
        "key": key,
        "q": args.query,
        "order": args.order,
        "video_type": args.video_type,
        "min_width": args.min_width,
        "per_page": per_page,
        "page": 1,
    }
    if args.editors_choice:
        params["editors_choice"] = "true"
    if args.category:
        params["category"] = args.category

    done = 0
    while done < args.max:
        data = search(params, cache_dir)
        hits = data.get("hits", [])
        if not hits:
            break
        if params["page"] == 1:
            print(f"ヒット数: {data.get('totalHits')} (API上限は最大500件)")

        for v in hits:
            if done >= args.max:
                break
            q, url = pick_url(v, args.quality)
            if not url:
                print(f"[skip] id={v['id']} ダウンロードURLなし")
                continue

            dest = out / f"pixabay_{v['id']}_{q}.mp4"
            if dest.exists():
                print(f"[exist] {dest.name}")
                done += 1
                continue

            try:
                print(f"[get ] {dest.name}  ({v.get('duration')}秒)")
                download(url, dest)
            except requests.RequestException as e:
                print(f"[fail] id={v['id']}: {e}")
                continue

            meta[str(v["id"])] = {
                "file": dest.name,
                "pageURL": v.get("pageURL"),
                "user": v.get("user"),
                "tags": v.get("tags"),
                "quality": q,
            }
            meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            done += 1
            time.sleep(args.delay)

        if len(hits) < per_page or params["page"] * per_page >= data.get("totalHits", 0):
            break
        params["page"] += 1

    print(f"完了: {done}本 -> {out.resolve()}")


if __name__ == "__main__":
    main()