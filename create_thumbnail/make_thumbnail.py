#!/usr/bin/env python3
"""
サムネイル合成スクリプト
LLMが出力したJSON(candidates / best)を読み込み、背景+キャラ+縁取り文字でPNGを作る。

使い方:
  python make_thumbnail.py -j thumb.json -f NotoSansCJK-Black.ttc
  python make_thumbnail.py -j thumb.json -f font.ttf -b background.jpg -c char.png -o out/
  python make_thumbnail.py -j thumb.json -f font.ttf --all      # 3案すべて出力

必要: pip install pillow
"""
import argparse
import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter

# ====== 設定(ここを触れば見た目を調整できる) ======
W, H = 1280, 720

# 行の役割ごとの文字色
ROLE_COLORS = {
    "situation": (255, 77, 148),   # ピンク
    "quote_a":   (255, 255, 255),  # 白
    "quote_b":   (255, 255, 255),  # 白
    "turn":      (0, 220, 235),    # 水色
    "hook":      (255, 40, 40),    # 赤
}
DEFAULT_COLOR = (255, 255, 255)
EMPHASIS_COLOR = (255, 235, 0)     # 強調部分は黄色
EMPHASIS_SCALE = 1.12              # 強調部分の拡大率

# 行ごとの基準フォントサイズ(上限)。幅に収まらなければ自動縮小される
BASE_SIZE = {
    "situation": 74,
    "quote_a":   74,
    "quote_b":   74,
    "turn":      74,
    "hook":      96,   # 最終行は大きく
}
DEFAULT_BASE = 74
MIN_SIZE = 40

MARGIN_X = 40              # 左右余白
MARGIN_Y = 30              # 上下余白
TEXT_MAX_WIDTH = W - 2 * MARGIN_X - 0   # キャラと重なる場合は小さくする
LINE_GAP = 14              # 行間
OUTER_STROKE = 8           # 外側の黒縁
INNER_STROKE = 4           # 内側の白縁
SHADOW_OFFSET = (5, 6)
SHADOW_BLUR = 4
SHADOW_ALPHA = 140
# =====================================================


# フォント未指定時に探す候補(太字を優先)。先に見つかったものを使う
FONT_CANDIDATES = [
    "./fonts/*.ttf", "./fonts/*.otf", "./fonts/*.ttc",            # このスクリプトの隣のfontsフォルダ
    "C:/Windows/Fonts/YuGothB.ttc", "C:/Windows/Fonts/meiryob.ttc",
    "C:/Windows/Fonts/msgothic.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W8.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
]


def find_font() -> str:
    import glob
    here = Path(__file__).resolve().parent
    for pat in FONT_CANDIDATES:
        pat = str(here / pat[2:]) if pat.startswith("./") else pat
        hit = sorted(glob.glob(pat))
        if hit:
            return hit[0]
    sys.exit("日本語フォントが見つかりません。-f でフォントファイルを指定するか、"
             "スクリプトの隣に fonts フォルダを作ってフォントを入れてください。")


def load_font(path: str, size: int, index: int = 0) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size, index=index)
    except Exception as e:
        sys.exit(f"フォントを読み込めません: {path}\n{e}")


def split_by_emphasis(text: str, emphasis: str):
    """text を [(部分文字列, 強調か)] に分割する(最初に一致した1か所のみ)"""
    if emphasis and emphasis in text:
        i = text.index(emphasis)
        parts = [
            (text[:i], False),
            (emphasis, True),
            (text[i + len(emphasis):], False),
        ]
        return [(t, e) for t, e in parts if t]
    return [(text, False)]


def measure(segments, font_path, size, font_index):
    """行全体の幅と、各セグメント用フォントを返す"""
    fonts, total = [], 0
    dummy = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for t, emph in segments:
        s = int(size * EMPHASIS_SCALE) if emph else size
        f = load_font(font_path, s, font_index)
        fonts.append(f)
        total += dummy.textlength(t, font=f)
    # 縁取り分の余白
    total += OUTER_STROKE * 2
    return total, fonts


def fit_line(segments, font_path, base_size, max_width, font_index):
    """幅に収まる最大サイズを探す"""
    size = base_size
    while size >= MIN_SIZE:
        width, fonts = measure(segments, font_path, size, font_index)
        if width <= max_width:
            return size, width, fonts
        size -= 2
    width, fonts = measure(segments, font_path, MIN_SIZE, font_index)
    return MIN_SIZE, width, fonts


def draw_outlined(draw, xy, text, font, fill):
    """黒縁 → 白縁 → 本体 の順に描く(ベースライン基準)"""
    x, y = xy
    draw.text((x, y), text, font=font, anchor="ls",
              fill=(0, 0, 0), stroke_width=OUTER_STROKE, stroke_fill=(0, 0, 0))
    draw.text((x, y), text, font=font, anchor="ls",
              fill=(255, 255, 255), stroke_width=INNER_STROKE, stroke_fill=(255, 255, 255))
    draw.text((x, y), text, font=font, anchor="ls", fill=fill)


def make_default_background() -> Image.Image:
    """背景画像が無い場合の夕焼け風グラデーション"""
    img = Image.new("RGB", (W, H))
    px = img.load()
    top, mid, bot = (20, 20, 50), (200, 90, 60), (255, 190, 110)
    for y in range(H):
        t = y / (H - 1)
        if t < 0.6:
            k = t / 0.6
            c = tuple(int(top[i] + (mid[i] - top[i]) * k) for i in range(3))
        else:
            k = (t - 0.6) / 0.4
            c = tuple(int(mid[i] + (bot[i] - mid[i]) * k) for i in range(3))
        for x in range(W):
            px[x, y] = c
    return img


def cover_resize(img: Image.Image, w: int, h: int) -> Image.Image:
    """アスペクト比を保って中央トリミングで埋める"""
    r = max(w / img.width, h / img.height)
    img = img.resize((int(img.width * r) + 1, int(img.height * r) + 1), Image.LANCZOS)
    l, t = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((l, t, l + w, t + h))


def paste_character(base: Image.Image, char_path: str, height_ratio=0.42, margin=20):
    """右上にキャラ画像を貼る(透過PNG推奨)"""
    ch = Image.open(char_path).convert("RGBA")
    target_h = int(H * height_ratio)
    ch = ch.resize((int(ch.width * target_h / ch.height), target_h), Image.LANCZOS)
    base.alpha_composite(ch, (W - ch.width - margin, margin))
    return ch.size


def render(candidate: dict, font_path: str, font_index: int,
           background_path: str | None, char_path: str | None,
           darken: float) -> Image.Image:
    # --- 背景 ---
    background = Image.open(background_path).convert("RGB") if background_path else make_default_background()
    canvas = cover_resize(background, W, H).convert("RGBA")
    if darken > 0:  # 文字を読みやすくするため少し暗くする
        canvas = Image.blend(canvas, Image.new("RGBA", (W, H), (0, 0, 0, 255)), darken)

    # --- キャラ ---
    char_w = 0
    if char_path:
        char_w, _ = paste_character(canvas, char_path)

    # --- テキスト準備 ---
    lines = candidate["lines"]
    layouts = []
    for ln in lines:
        text = ln["text"].strip()
        segs = split_by_emphasis(text, ln.get("emphasis", ""))
        base = BASE_SIZE.get(ln["role"], DEFAULT_BASE)
        # 1〜2行目はキャラと重なりやすいので、幅制限を少し狭める
        max_w = TEXT_MAX_WIDTH
        size, width, fonts = fit_line(segs, font_path, base, max_w, font_index)
        # 行の高さ(強調で大きくなる分も考慮)
        asc = max(f.getmetrics()[0] for f in fonts)
        desc = max(f.getmetrics()[1] for f in fonts)
        layouts.append(dict(ln=ln, segs=segs, fonts=fonts, width=width,
                            asc=asc, desc=desc))

    total_h = sum(l["asc"] + l["desc"] for l in layouts) + LINE_GAP * (len(layouts) - 1)
    avail_h = H - 2 * MARGIN_Y
    # 縦に収まらなければ行間を詰める
    gap = LINE_GAP
    if total_h > avail_h:
        gap = max(0, LINE_GAP - (total_h - avail_h) // max(1, len(layouts) - 1) - 1)
        total_h = sum(l["asc"] + l["desc"] for l in layouts) + gap * (len(layouts) - 1)
    y = MARGIN_Y + max(0, (avail_h - total_h) // 2)

    # --- 影レイヤーと本体レイヤーを分けて描画 ---
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    text_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd, td = ImageDraw.Draw(shadow), ImageDraw.Draw(text_layer)

    dummy = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for l in layouts:
        baseline = y + l["asc"]
        x = (W - l["width"]) // 2 + OUTER_STROKE  # 中央寄せ
        color = ROLE_COLORS.get(l["ln"]["role"], DEFAULT_COLOR)
        for (t, emph), f in zip(l["segs"], l["fonts"]):
            fill = EMPHASIS_COLOR if emph else color
            sd.text((x + SHADOW_OFFSET[0], baseline + SHADOW_OFFSET[1]), t, font=f,
                    anchor="ls", fill=(0, 0, 0, SHADOW_ALPHA),
                    stroke_width=OUTER_STROKE, stroke_fill=(0, 0, 0, SHADOW_ALPHA))
            draw_outlined(td, (x, baseline), t, f, fill)
            x += dummy.textlength(t, font=f)
        y += l["asc"] + l["desc"] + gap

    shadow = shadow.filter(ImageFilter.GaussianBlur(SHADOW_BLUR))
    canvas.alpha_composite(shadow)
    canvas.alpha_composite(text_layer)
    return canvas.convert("RGB")


def validate(candidate: dict):
    for ln in candidate["lines"]:
        n = len(ln["text"])
        if n > 18:
            print(f"  ⚠ 18文字超: ({n}文字) {ln['text']}")
        if ln.get("emphasis") and ln["emphasis"] not in ln["text"]:
            print(f"  ⚠ emphasis が本文に無い: {ln['emphasis']}")


def extract_json(raw: str) -> dict:
    """```json で囲まれていても読めるようにする"""
    raw = raw.strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        sys.exit("JSONが見つかりません")
    return json.loads(m.group(0))


def main():
    ap = argparse.ArgumentParser(description="JSON→サムネ画像合成")
    ap.add_argument("-j", "--json", required=True, help="LLM出力のJSONファイル")
    ap.add_argument("-f", "--font", help="日本語太字フォント(ttf/otf/ttc)。省略時は自動検出")
    ap.add_argument("--font-index", type=int, default=0, help="ttcの場合のフォント番号")
    ap.add_argument("-b", "--background", "--bg", metavar="PATH", help="背景画像(省略時は夕焼けグラデ)")
    ap.add_argument("-c", "--char", help="キャラ画像(透過PNG推奨・右上に配置)")
    ap.add_argument("-o", "--out", default="output", help="出力フォルダ")
    ap.add_argument("-n", "--name", default="thumb", help="出力ファイル名の接頭辞")
    ap.add_argument("--index", type=int, help="使う案の番号(省略時はbest)")
    ap.add_argument("--all", action="store_true", help="全案を出力")
    ap.add_argument("--darken", type=float, default=0.25, help="背景を暗くする度合い 0〜1")
    a = ap.parse_args()

    if not a.font:
        a.font = find_font()
        print(f"フォント自動検出: {a.font}")

    data = extract_json(Path(a.json).read_text(encoding="utf-8"))
    cands = data["candidates"]
    if a.all:
        targets = list(range(len(cands)))
    else:
        targets = [a.index if a.index is not None else data.get("best", 0)]

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for i in targets:
        print(f"案{i}: {cands[i].get('angle', '')}")
        validate(cands[i])
        img = render(cands[i], a.font, a.font_index, a.background, a.char, a.darken)
        path = out / f"{a.name}_{i}.png"
        img.save(path)
        print(f"  → {path}")


if __name__ == "__main__":
    main()