"""サムネイルの新しい型の見本と、見比べ用の一覧画像を作る (ブリーフ 033)。

本番の ThumbnailGenerator は使わず・変えない。見本だけを作る別の道具。
背景は既定では本番の回の thumbnail_bg.png (画像段が作った物) を使い回し、文字・札・色だけを作り直す。
--bg-dir に「<回のキー>.png」があればそちらを使う (gen_bg で作った背景など)。

型 (ジャンル): health (健康・暖色) / it (IT・寒色) / life (くらし・緑)
案 (配置):
    A  縁取り: 背景いっぱい + 左に濃い色のぼかし幕 + 白い極太文字に太い縁
    B  座布団: 背景いっぱい + 行ごとに色の帯を敷いて白い極太文字
    C  色面:   左 6 割を型の色で塗り、右に被写体を大きく寄せる

例 (Mac):
    /Users/tada/.venvs/arg-test/bin/python scripts/thumbnail_style_samples.py \\
        --out /tmp/arg030_thumb033 --font-dir /Users/tada/radio-fonts

出力 (<out>/):
    full/<回>_<案>.png              原寸 (1280x720) の見本
    current/<回>.png                 今のサムネイル (本番の thumbnail.png の写し)
    1_episode_<回>.jpg               回ごとに「今」と案 A/B/C を並べた一覧
    2_list_<案>.jpg                  案ごとに 4 回分を幅 320px で縦に並べた一覧 (今の型は 2_list_current.jpg)
    2_list_all.jpg                   今・A・B・C を 4 回分、幅 320px で並べた一覧
    index.txt                        使った字体・背景・字の大きさ (今の型の字の大きさの見積もりも)
"""
from __future__ import annotations

import argparse
import math
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

W, H = 1280, 720
RENDER_OUT = Path("/Users/tada/arg-render/output")


# ---------------------------------------------------------------------------
# 型 (ジャンル)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Genre:
    key: str
    label: str
    base: tuple  # 札・色面・座布団の色
    dark: tuple  # 縁・幕の色
    accent: tuple  # 強調の 1 語
    tag_shape: str  # pill / rect / tab


GENRES = {
    # 暖色: 明るい橙。明るさは中くらい
    "health": Genre("health", "健康", (238, 98, 24), (74, 26, 4), (255, 226, 60), "pill"),
    # 寒色: 濃い青。3 つの中でいちばん暗い
    "it": Genre("it", "IT", (22, 82, 214), (4, 12, 38), (70, 228, 255), "rect"),
    # くらし: 緑。暖色・寒色のどちらにも寄らない
    "life": Genre("life", "くらし", (34, 150, 92), (8, 46, 28), (190, 255, 120), "tab"),
}


# ---------------------------------------------------------------------------
# 見本にする回
# ---------------------------------------------------------------------------
@dataclass
class Episode:
    key: str
    genre: str
    title: str  # thumbnail_title (本番の値)
    emphasis: str  # 色を変える 1 語
    date: str
    run: str  # ~/arg-render/output の書き出しの run
    video_title: str
    focus: tuple = (0.80, 0.70)  # 被写体のおおよその位置 (背景の幅・高さに対する比)
    lines: list = field(default_factory=list)


EPISODES = [
    Episode("vitd", "health", "冬のビタミンD足りてる？", "ビタミンD", "2026.12.05", "20261205_223812",
            "冬のビタミンD、日本人は足りている？", focus=(0.72, 0.62)),
    Episode("ai", "it", "AIは1社に決めなくていい", "1社", "2026.12.04", "20261204_075258",
            "AIは1社に決めなくていい？", focus=(0.70, 0.80)),
    Episode("humid", "life", "加湿器の選び方と手入れ", "加湿器", "2026.11.20", "20261120_070011",
            "加湿器の選び方と手入れ", focus=(0.80, 0.80)),
    Episode("phone", "health", "寝る前のスマホは悪いのか", "スマホ", "2026.11.10", "20261110_034153",
            "寝る前のスマホは本当に睡眠に悪い？", focus=(0.76, 0.72)),
]

# 型に合わせて作った背景 (thumbnail_style_bg.py) の被写体のおおよその位置
NEW_BG_FOCUS = {"vitd": (0.90, 0.72), "ai": (0.80, 0.60), "humid": (0.80, 0.62), "phone": (0.82, 0.62)}

PLANS = {
    "A": "縁取り(背景いっぱい+左の幕)",
    "B": "座布団(行ごとの色の帯)",
    "C": "色面(左 6 割を型の色、被写体を右に大きく)",
    "R": "色面・背景は今の回の物(作り直さない)",
}
# R は C の配置で、背景だけ本番の回の thumbnail_bg.png を使い回す (色で型に寄せる)
LAYOUT = {"A": "A", "B": "B", "C": "C", "R": "C"}


# ---------------------------------------------------------------------------
# 字体
# ---------------------------------------------------------------------------
def find_font(font_dir: Path | None) -> Path:
    candidates = []
    if font_dir:
        candidates += [font_dir / "BIZUDPGothic-Bold.ttf", font_dir / "BIZUDPGothic-Regular.ttf"]
    candidates += [Path("/Users/tada/radio-fonts/BIZUDPGothic-Bold.ttf")]
    for path in candidates:
        if path.is_file():
            return path
    raise SystemExit(f"bold font not found: {candidates}")


class Fonts:
    def __init__(self, bold: Path):
        self.bold = bold
        self._cache = {}

    def get(self, size: int) -> ImageFont.FreeTypeFont:
        if size not in self._cache:
            self._cache[size] = ImageFont.truetype(str(self.bold), size)
        return self._cache[size]


# ---------------------------------------------------------------------------
# 題の折り返し (2 行以内)
# ---------------------------------------------------------------------------
def split_two_lines(title: str, font: ImageFont.FreeTypeFont) -> list[str]:
    """BudouX の文節の切れ目のうち、長い方の行がいちばん短くなる所で 2 行に分ける。"""
    from budoux import load_default_japanese_parser

    # 6 字以下の短い題だけ 1 行のまま
    if len(title) <= 6:
        return [title]
    chunks = load_default_japanese_parser().parse(title)
    budoux_cuts = set()
    pos = 0
    for chunk in chunks[:-1]:
        pos += len(chunk)
        budoux_cuts.add(pos)
    # 文節が長すぎるとき (「ビタミンD足りてる？」) 用に、字の種類が変わる所も切れ目の候補にする
    # (カタカナ・英数 ⇔ 漢字・ひらがな。句読点・小さい字・長音の前では切らない)
    def kind(ch: str) -> str:
        if ch.isascii() and ch.isalnum():
            return "latin"
        if "゠" <= ch <= "ヿ":
            return "kata"
        return "other"

    class_cuts = {
        i for i in range(1, len(title))
        if kind(title[i - 1]) != kind(title[i])
        and title[i] not in "ー・、。？！?!）」ぁぃぅぇぉっゃゅょァィゥェォッャュョ"
        and {kind(title[i - 1]), kind(title[i])} != {"latin", "kata"}  # ビタミンD・Wi-Fi などの語の中
    }

    def best_of(cuts):
        best = None
        for i in sorted(cuts):
            a, b = title[:i], title[i:]
            width = max(font.getlength(a), font.getlength(b))
            if best is None or width < best[0]:
                best = (width, [a, b])
        return best

    by_budoux = best_of(budoux_cuts)
    by_class = best_of(budoux_cuts | class_cuts)
    if by_budoux is None:
        return by_class[1] if by_class else [title]
    # 文節の切れ目を優先し、字の種類の切れ目は長い行が 2 割以上短くなるときだけ使う
    if by_class and by_class[0] < by_budoux[0] * 0.8:
        return by_class[1]
    return by_budoux[1]


def spans(line: str, emphasis: str) -> list[tuple[str, bool]]:
    if emphasis and emphasis in line:
        i = line.index(emphasis)
        out = [(line[:i], False), (emphasis, True), (line[i + len(emphasis):], False)]
        return [s for s in out if s[0]]
    return [(line, False)]


def fit_size(fonts: Fonts, lines: list[str], max_w: int, max_h: int, top: int = 190, low: int = 60) -> int:
    for size in range(top, low - 1, -2):
        font = fonts.get(size)
        width = max(font.getlength(line) for line in lines)
        height = size * (1.22 * len(lines) - 0.22)
        if width <= max_w and height <= max_h:
            return size
    return low


# ---------------------------------------------------------------------------
# 描画の部品
# ---------------------------------------------------------------------------
def cover(img: Image.Image, w: int, h: int, zoom: float = 1.0, focus=(0.5, 0.5)) -> Image.Image:
    """w x h を埋めるように拡大し、focus の点が枠の同じ比の位置に来るように切る (zoom > 1 で寄る)。"""
    scale = max(w / img.width, h / img.height) * zoom
    big = img.resize((max(w, round(img.width * scale)), max(h, round(img.height * scale))), Image.Resampling.LANCZOS)
    fx, fy = focus
    left = min(max(0, round(big.width * fx - w * fx)), big.width - w)
    top = min(max(0, round(big.height * fy - h * fy)), big.height - h)
    return big.crop((left, top, left + w, top + h))


def grade(img: Image.Image, genre: Genre, focus_xy=None, strong: bool = True) -> Image.Image:
    """型ごとの背景の色合い。健康 = 明るく暖かく / IT = 暗く青く + 被写体に光 / くらし = ほぼそのまま。

    strong=False は型に合わせて作った背景 (thumbnail_style_bg.py) 用で、ほとんど手を入れない。
    """
    img = img.convert("RGB")
    if not strong:
        return ImageEnhance.Color(img).enhance(1.08)
    if genre.key == "health":
        img = ImageEnhance.Brightness(img).enhance(1.10)
        img = ImageEnhance.Color(img).enhance(1.15)
        img = Image.blend(img, Image.new("RGB", img.size, (255, 170, 90)), 0.12)
    elif genre.key == "it":
        img = ImageEnhance.Color(img).enhance(0.30)
        img = ImageEnhance.Brightness(img).enhance(0.38)
        img = Image.blend(img, Image.new("RGB", img.size, (6, 24, 80)), 0.45)
        if focus_xy:
            glow = Image.new("L", img.size, 0)
            gd = ImageDraw.Draw(glow)
            cx, cy = focus_xy
            r = int(img.height * 0.55)
            gd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=150)
            glow = glow.filter(ImageFilter.GaussianBlur(r * 0.45))
            img = Image.composite(Image.new("RGB", img.size, (90, 200, 255)), img, glow.point(lambda v: v * 0.45))
    else:
        img = ImageEnhance.Brightness(img).enhance(1.03)
        img = ImageEnhance.Color(img).enhance(1.05)
    return img


def left_scrim(img: Image.Image, color: tuple, reach: float, strength: float) -> Image.Image:
    """左から右へ薄くなる色の幕。"""
    mask = Image.new("L", (img.width, 1))
    end = int(img.width * reach)
    for x in range(img.width):
        t = max(0.0, 1.0 - x / end) if end else 0.0
        mask.putpixel((x, 0), int(255 * strength * (t ** 0.9)))
    mask = mask.resize(img.size)
    return Image.composite(Image.new("RGB", img.size, color), img, mask)


def draw_spans(draw: ImageDraw.ImageDraw, x: int, baseline: int, line: str, emphasis: str, font,
               fill, accent, outline=None, outline_w: int = 0, fatten: int = 0):
    """1 行を描く (強調の語だけ色を変える)。outline があれば先に縁を描く。fatten は同じ色の縁で字を太らせる。"""
    parts = spans(line, emphasis)
    if outline is not None and outline_w:
        cx = x
        for text, _emph in parts:
            draw.text((cx, baseline), text, font=font, fill=outline, anchor="ls",
                      stroke_width=outline_w + fatten, stroke_fill=outline)
            cx += font.getlength(text)
    cx = x
    for text, emph in parts:
        color = accent if emph else fill
        draw.text((cx, baseline), text, font=font, fill=color, anchor="ls",
                  stroke_width=fatten, stroke_fill=color)
        cx += font.getlength(text)


def draw_tag(img: Image.Image, fonts: Fonts, genre: Genre, inverted: bool = False):
    """左上の札。形も型ごとに変える (健康 = 丸い札 / IT = 角の札 / くらし = 上に屋根の付いた札)。"""
    draw = ImageDraw.Draw(img)
    font = fonts.get(54)
    text_w = font.getlength(genre.label)
    pad_x, h = 30, 82
    x0, y0 = 36, 32
    x1, y1 = x0 + text_w + pad_x * 2, y0 + h
    bg = (255, 255, 255) if inverted else genre.base
    fg = genre.base if inverted else (255, 255, 255)
    edge = genre.dark
    if genre.tag_shape == "pill":
        draw.rounded_rectangle((x0 - 4, y0 - 4, x1 + 4, y1 + 4), radius=h // 2 + 4, fill=edge)
        draw.rounded_rectangle((x0, y0, x1, y1), radius=h // 2, fill=bg)
    elif genre.tag_shape == "rect":
        draw.rectangle((x0 - 4, y0 - 4, x1 + 4, y1 + 4), fill=edge)
        draw.rectangle((x0, y0, x1, y1), fill=bg)
        draw.rectangle((x0, y1 - 10, x1, y1), fill=(70, 228, 255) if not inverted else genre.base)
    else:
        roof = 26
        draw.rounded_rectangle((x0 - 4, y0 - 4, x1 + 4, y1 + 4), radius=16, fill=edge)
        draw.polygon([(x0 - 4, y0 + 2), ((x0 + x1) / 2, y0 - roof - 6), (x1 + 4, y0 + 2)], fill=edge)
        draw.rounded_rectangle((x0, y0, x1, y1), radius=14, fill=bg)
        draw.polygon([(x0 + 2, y0 + 4), ((x0 + x1) / 2, y0 - roof), (x1 - 2, y0 + 4)], fill=bg)
    draw.text(((x0 + x1) / 2, (y0 + y1) / 2 + 2), genre.label, font=font, fill=fg, anchor="mm",
              stroke_width=1, stroke_fill=fg)
    return y1


def draw_date(img: Image.Image, fonts: Fonts, date: str):
    """制作日の札: 右上の隅に小さく、灰色で (目立つ色は使わない)。"""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font = fonts.get(30)
    w = font.getlength(date)
    x1, y0 = W - 22, 20
    x0, y1 = x1 - w - 24, y0 + 44
    draw.rounded_rectangle((x0, y0, x1, y1), radius=8, fill=(0, 0, 0, 110))
    draw.text(((x0 + x1) / 2, (y0 + y1) / 2 + 1), date, font=font, fill=(225, 225, 225, 230), anchor="mm")
    img.paste(Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB"))


# ---------------------------------------------------------------------------
# 案
# ---------------------------------------------------------------------------
def render(plan: str, ep: Episode, bg: Image.Image, fonts: Fonts, focus=None, strong: bool = True
           ) -> tuple[Image.Image, dict]:
    genre = GENRES[ep.genre]
    focus = focus or ep.focus
    layout = LAYOUT[plan]
    info = {}
    if layout in ("A", "B"):
        # 被写体を少し大きく (右寄りのまま 1.2 倍)
        img = cover(bg, W, H, zoom=1.1, focus=focus)
        img = grade(img, genre, focus_xy=(int(W * focus[0]), int(H * focus[1])), strong=strong)
        if layout == "A":
            # 幕は IT なら濃紺、健康・くらしは型の色を暗くした色 (明るい背景が濁らないように)
            scrim = genre.dark if genre.key == "it" else tuple(int(c * 0.62) for c in genre.base)
            img = left_scrim(img, scrim, reach=0.72, strength=0.92)
        text_box = (52, 140, int(W * 0.60), H - 60)
    else:
        panel_w = int(W * 0.62)
        right = cover(bg, W - panel_w + 80, H, zoom=1.5, focus=focus)
        right = grade(right, genre, focus_xy=(int(right.width * 0.5), int(right.height * focus[1])), strong=strong)
        img = Image.new("RGB", (W, H), genre.base)
        img.paste(right, (panel_w - 80, 0))
        # 斜めの境目
        draw = ImageDraw.Draw(img)
        draw.polygon([(0, 0), (panel_w + 30, 0), (panel_w - 60, H), (0, H)], fill=genre.base)
        draw.line([(panel_w + 30, 0), (panel_w - 60, H)], fill=genre.dark, width=10)
        text_box = (44, 140, panel_w - 70, H - 50)

    x0, y0, x1, y1 = text_box
    max_w, max_h = x1 - x0, y1 - y0
    lines = split_two_lines(ep.title, fonts.get(100))
    size = fit_size(fonts, lines, max_w - 24, max_h)
    font = fonts.get(size)
    info.update(lines=lines, size=size)
    line_h = int(size * 1.22)
    block_h = line_h * (len(lines) - 1) + size
    top = y0 + (max_h - block_h) // 2
    draw = ImageDraw.Draw(img)
    fatten = max(2, size // 40)

    for i, line in enumerate(lines):
        baseline = top + i * line_h + int(size * 0.88)
        if layout == "A":
            draw_spans(draw, x0, baseline, line, ep.emphasis, font, (255, 255, 255), genre.accent,
                       outline=genre.dark, outline_w=max(8, size // 11), fatten=fatten)
        elif layout == "B":
            lw = font.getlength(line)
            pad = int(size * 0.16)
            band = (x0 - pad, baseline - int(size * 0.98), x0 + lw + pad, baseline + int(size * 0.20))
            shadow = tuple(v + 8 for v in band)
            draw.rectangle(shadow, fill=genre.dark)
            draw.rectangle(band, fill=genre.base)
            draw_spans(draw, x0, baseline, line, ep.emphasis, font, (255, 255, 255), genre.accent,
                       outline=genre.dark, outline_w=max(3, size // 30), fatten=fatten)
        else:
            draw_spans(draw, x0, baseline, line, ep.emphasis, font, (255, 255, 255), genre.accent,
                       outline=genre.dark, outline_w=max(5, size // 18), fatten=fatten)

    draw_tag(img, fonts, genre, inverted=(layout == "C"))
    draw_date(img, fonts, ep.date)
    return img, info


# ---------------------------------------------------------------------------
# v2 (PM 12/6 16:07 の直し): C の字を大きく・主役を右の面に・右の面をぼかさない
# ---------------------------------------------------------------------------
V2_PANEL = 0.62  # 色面の幅 (C と同じ)
V2_LINE_PITCH = 1.10  # 行送り (字の大きさに対する比)
# 札 (下端 y=114) の下から下端の手前まで。右は色面の斜めの境目 (上で x=823、下で x=733) の手前の x=716。
# 文字の塊は上下の真ん中に置くので、いちばん下の行でも境目まで 20px 以上空く
V2_TEXT_BOX = (36, 132, 716, H - 30)


def cut_points(title: str) -> tuple[set, set]:
    """(文節の切れ目, 字の種類の変わり目)。split_two_lines と同じ決まり。"""
    from budoux import load_default_japanese_parser

    budoux_cuts, pos = set(), 0
    for chunk in load_default_japanese_parser().parse(title)[:-1]:
        pos += len(chunk)
        budoux_cuts.add(pos)

    def kind(ch: str) -> str:
        if ch.isascii() and ch.isalnum():
            return "latin"
        if "゠" <= ch <= "ヿ":
            return "kata"
        return "other"

    class_cuts = {
        i for i in range(1, len(title))
        if kind(title[i - 1]) != kind(title[i])
        and title[i] not in "ー・、。？！?!）」ぁぃぅぇぉっゃゅょァィゥェォッャュョ"
        and {kind(title[i - 1]), kind(title[i])} != {"latin", "kata"}
    }
    # て形の後 (「決めなくて|いい」「使って|みた」)。BudouX が 1 つの文節にまとめる所
    te_cuts = {
        i for i in range(2, len(title) - 1)
        if title[i - 1] in "てで" and "぀" <= title[i] <= "ゟ"
        and title[i] not in "ぁぃぅぇぉっゃゅょ"
    }
    return budoux_cuts, class_cuts | te_cuts


def v2_metrics(size: int) -> tuple[int, int]:
    """(縁の太さ, 太らせる幅)。C と同じ比。"""
    return max(5, size // 18), max(2, size // 40)


def v2_fit(fonts: Fonts, lines: list[str], max_w: int, max_h: int) -> int:
    """縁を含めて箱に収まる一番大きい字の大きさ。"""
    for size in range(240, 59, -2):
        font = fonts.get(size)
        outline, fatten = v2_metrics(size)
        width = max(font.getlength(line) for line in lines) + 2 * (outline + fatten)
        height = size * (V2_LINE_PITCH * (len(lines) - 1) + 1) + 2 * (outline + fatten)
        if width <= max_w and height <= max_h:
            return size
    return 60


def v2_layout(title: str, fonts: Fonts, max_w: int, max_h: int) -> tuple[list[str], int]:
    """1〜3 行の分け方のうち、字が一番大きくなる物。

    切れ目は文節を優先し、字の種類の変わり目は字が 1 割以上大きくなるときだけ使う。
    1 字だけの行は作らない。大きさが同じなら行の少ない方。
    """
    from itertools import combinations

    budoux_cuts, class_cuts = cut_points(title)

    def best(cuts: set):
        result = None
        for n in (1, 2, 3):
            for chosen in combinations(sorted(cuts), n - 1):
                edges = [0, *chosen, len(title)]
                lines = [title[a:b] for a, b in zip(edges, edges[1:])]
                if n > 1 and min(len(line) for line in lines) < 2:
                    continue
                size = v2_fit(fonts, lines, max_w, max_h)
                if result is None or size > result[1]:
                    result = (lines, size)
        return result

    by_budoux = best(budoux_cuts)
    by_all = best(budoux_cuts | class_cuts)
    if by_all[1] >= by_budoux[1] * 1.1:
        return by_all
    return by_budoux


def render_v2(ep: Episode, right_bg: Image.Image, fonts: Fonts) -> tuple[Image.Image, dict]:
    """直した C。右の面は縦長で作った背景 (主役が真ん中) を縮めて貼る (拡大しない)。"""
    genre = GENRES[ep.genre]
    panel_w = int(W * V2_PANEL)
    x_left = panel_w - 60 - 10  # 斜めの境目のいちばん左 (下端) より少し左から
    right = cover(right_bg, W - x_left, H, zoom=1.0, focus=(0.5, 0.5))
    scale = max((W - x_left) / right_bg.width, H / right_bg.height)
    img = Image.new("RGB", (W, H), genre.base)
    img.paste(ImageEnhance.Color(right).enhance(1.08), (x_left, 0))
    draw = ImageDraw.Draw(img)
    draw.polygon([(0, 0), (panel_w + 30, 0), (panel_w - 60, H), (0, H)], fill=genre.base)
    draw.line([(panel_w + 30, 0), (panel_w - 60, H)], fill=genre.dark, width=10)

    x0, y0, x1, y1 = V2_TEXT_BOX
    lines, size = v2_layout(ep.title, fonts, x1 - x0, y1 - y0)
    font = fonts.get(size)
    outline, fatten = v2_metrics(size)
    pitch = int(size * V2_LINE_PITCH)
    block_h = pitch * (len(lines) - 1) + size
    top = y0 + (y1 - y0 - block_h) // 2
    for i, line in enumerate(lines):
        baseline = top + i * pitch + int(size * 0.88)
        draw_spans(draw, x0 + outline + fatten, baseline, line, ep.emphasis, font, (255, 255, 255), genre.accent,
                   outline=genre.dark, outline_w=outline, fatten=fatten)
    draw_tag(img, fonts, genre, inverted=True)
    draw_date(img, fonts, ep.date)
    return img, {"lines": lines, "size": size, "right_scale": scale}


V2_PICKS = {"vitd": 3, "ai": 3, "humid": 2, "phone": 1}


def main_v2(args, fonts: Fonts, regular: Path) -> int:
    """v2 の見本: 直した C の原寸 4 枚と、一覧の大きさで「今の型 / 前回の C / 直した C」を並べた 1 枚。"""
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    picks = {**V2_PICKS, **{k: int(v) for k, v in (p.split("=") for p in args.bg_pick.split(",") if p)}}
    # 前回 (v1) の C: コミットした原寸と、その index.txt の字の大きさ (背景の /tmp は消えたため作り直さない)
    import re

    prev_sizes = {}
    for line in (args.prev_dir / "index.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s+C: (\w+)_C\.png 字の大きさ (\d+)px 行=(.*?) \(", line)
        if m:
            prev_sizes[m.group(1)] = (int(m.group(2)), m.group(3))
    index = [f"bold font: {fonts.bold}", "幅 320px での字の大きさ (px) = 原寸の字の大きさ ÷ 4", ""]
    table = ["| 回 | 今の型 | 前回の C | 直した C | 直した C の行 |", "|---|---|---|---|---|"]
    cols = {"current": [], "prev": [], "v2": []}
    for ep in EPISODES:
        run = args.render_out / ep.run
        current = Image.open(run / "thumbnail.png").convert("RGB")
        cur_size, cur_lines = current_font_size(ep.title, regular)
        prev = Image.open(args.prev_dir / f"3_recommended_C_{ep.key}.png").convert("RGB")
        prev_info = {"size": prev_sizes[ep.key][0], "lines": prev_sizes[ep.key][1]}
        right_path = args.bg_dir / f"{ep.key}_c{picks[ep.key]}.png"
        right_bg = Image.open(right_path).convert("RGB")
        new, info = render_v2(ep, right_bg, fonts)
        new.save(out / f"C2_{ep.key}.png")
        cols["current"].append((ep, current))
        cols["prev"].append((ep, prev))
        cols["v2"].append((ep, new))
        index.append(f"[{ep.key}] {ep.title!r} 右の面: {right_path} ({right_bg.width}x{right_bg.height}、"
                     f"{info['right_scale']:.2f} 倍で貼った)")
        index.append(f"  今の型 {cur_size}px {cur_lines} / 前回の C {prev_info['size']}px {prev_info['lines']}"
                     f" / 直した C {info['size']}px {info['lines']}")
        table.append(f"| {ep.key} {ep.title} | {cur_size / 4:.1f} | {prev_info['size'] / 4:.1f} | "
                     f"{info['size'] / 4:.1f} | {' / '.join(info['lines'])} |")
    sheet = hstack([
        list_column(fonts, "今の型", cols["current"], with_titles=True),
        list_column(fonts, "前回の C", cols["prev"], with_titles=True),
        list_column(fonts, "直した C", cols["v2"], with_titles=True),
    ])
    sheet.save(out / "compare_list.jpg", quality=90)
    index += ["", *table]
    (out / "index.txt").write_text("\n".join(index) + "\n", encoding="utf-8")
    print("\n".join(index))
    print(f"wrote {out}")
    return 0


# ---------------------------------------------------------------------------
# 今の型の字の大きさ (ThumbnailGenerator._draw_title_text と同じ計算で見積もる)
# ---------------------------------------------------------------------------
def current_font_size(title: str, regular: Path) -> tuple[int, list[str]]:
    from budoux import load_default_japanese_parser

    chunks = load_default_japanese_parser().parse(title)
    test = ImageFont.truetype(str(regular), 100)
    lines, cur = [], ""
    for chunk in chunks:
        trial = cur + chunk
        if test.getlength(trial) <= 648 or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = chunk
    if cur:
        lines.append(cur)
    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    size = 180
    while size >= 40:
        font = ImageFont.truetype(str(regular), size)
        widths, heights = [], []
        for line in lines:
            b = draw.textbbox((0, 0), line, font=font)
            widths.append(b[2] - b[0])
            heights.append(b[3] - b[1])
        if max(widths) <= 648 and sum(heights) + int(size * 0.2) * (len(lines) - 1) <= 576:
            break
        size -= 5
    return size, lines


# ---------------------------------------------------------------------------
# 一覧画像
# ---------------------------------------------------------------------------
def label_bar(fonts: Fonts, text: str, width: int, size: int = 30, h: int = 48) -> Image.Image:
    bar = Image.new("RGB", (width, h), (24, 24, 24))
    ImageDraw.Draw(bar).text((12, h // 2), text, font=fonts.get(size), fill=(240, 240, 240), anchor="lm")
    return bar


def episode_sheet(fonts: Fonts, items: list[tuple[str, Image.Image]], out: Path):
    """2 列。各こまに見出しを付ける (スマホで縦に流して見る想定)。"""
    cell_w, cell_h, lab = 640, 360, 48
    cols = 2
    rows = math.ceil(len(items) / cols)
    sheet = Image.new("RGB", (cell_w * cols + 12 * (cols - 1), (cell_h + lab) * rows + 12 * (rows - 1)), (0, 0, 0))
    for i, (name, img) in enumerate(items):
        r, c = divmod(i, cols)
        x, y = c * (cell_w + 12), r * (cell_h + lab + 12)
        sheet.paste(label_bar(fonts, name, cell_w), (x, y))
        sheet.paste(img.resize((cell_w, cell_h), Image.Resampling.LANCZOS), (x, y + lab))
    sheet.save(out, quality=88)


def list_column(fonts: Fonts, name: str, thumbs: list[tuple[Episode, Image.Image]], with_titles: bool) -> Image.Image:
    """一覧の大きさ (幅 320px) で 4 回分を縦に。with_titles なら右に動画の題 (YouTube Studio の一覧の形)。"""
    tw, th, gap = 320, 180, 16
    text_w = 330 if with_titles else 0
    col = Image.new("RGB", (tw + text_w + 24, 56 + len(thumbs) * (th + gap) + 8), (255, 255, 255))
    d = ImageDraw.Draw(col)
    d.text((12, 28), name, font=fonts.get(26), fill=(20, 20, 20), anchor="lm")
    for i, (ep, img) in enumerate(thumbs):
        y = 56 + i * (th + gap)
        small = img.resize((tw, th), Image.Resampling.LANCZOS)
        col.paste(small, (12, y))
        # 尺の表示 (右下に YouTube が重ねる物の目安)
        d.rounded_rectangle((12 + tw - 62, y + th - 30, 12 + tw - 6, y + th - 6), radius=4, fill=(0, 0, 0))
        d.text((12 + tw - 34, y + th - 18), "21:34", font=fonts.get(16), fill=(255, 255, 255), anchor="mm")
        if with_titles:
            tx = 12 + tw + 14
            words = ep.video_title
            line1, line2 = words[:13], words[13:26]
            d.text((tx, y + 14), line1, font=fonts.get(22), fill=(15, 15, 15), anchor="lt")
            d.text((tx, y + 44), line2, font=fonts.get(22), fill=(15, 15, 15), anchor="lt")
    return col


def hstack(images: list[Image.Image], gap: int = 10, bg=(200, 200, 200)) -> Image.Image:
    h = max(i.height for i in images)
    out = Image.new("RGB", (sum(i.width for i in images) + gap * (len(images) - 1), h), bg)
    x = 0
    for img in images:
        out.paste(img, (x, 0))
        x += img.width + gap
    return out


# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--font-dir", type=Path, default=Path("/Users/tada/radio-fonts"))
    parser.add_argument("--render-out", type=Path, default=RENDER_OUT, help="本番の書き出しの output")
    parser.add_argument("--bg-dir", type=Path, default=None, help="<回>.png があれば背景に使う")
    parser.add_argument("--bg-pick", default="", help="使う候補の番号。例: vitd=3,ai=1")
    parser.add_argument("--recommend", default="C", help="原寸を 3_recommended_* に写す案")
    parser.add_argument("--lean", action="store_true", help="full/・current/ を書かず、一覧と推奨の原寸だけ書く")
    parser.add_argument("--v2", action="store_true",
                        help="直した C (v2) を作る。--bg-dir は縦長の背景 (thumbnail_style_bg.py --portrait)、"
                             "--prev-dir は前回の見本 (3_recommended_C_*.png と index.txt)")
    parser.add_argument("--prev-dir", type=Path, default=ROOT / ".pm" / "samples" / "033")
    args = parser.parse_args(argv)
    picks = {k: int(v) for k, v in (p.split("=") for p in args.bg_pick.split(",") if p)}

    bold = find_font(args.font_dir)
    regular = args.font_dir / "BIZUDPGothic-Regular.ttf"
    fonts = Fonts(bold)
    if args.v2:
        return main_v2(args, fonts, regular)
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    if not args.lean:
        for sub in ("full", "current"):
            (out / sub).mkdir(parents=True, exist_ok=True)

    index = [f"bold font: {bold}", f"regular font (今の型): {regular}", ""]
    rendered: dict[str, dict[str, Image.Image]] = {}
    for ep in EPISODES:
        run = args.render_out / ep.run
        old_bg_path = run / "thumbnail_bg.png"
        bg_path = old_bg_path
        new_bg = False
        if args.bg_dir:
            pick = picks.get(ep.key)
            cand = args.bg_dir / (f"{ep.key}_c{pick}.png" if pick else f"{ep.key}.png")
            if cand.is_file():
                bg_path, new_bg = cand, True
        current_path = run / "thumbnail.png"
        bg = Image.open(bg_path).convert("RGB")
        old_bg = Image.open(old_bg_path).convert("RGB")
        current = Image.open(current_path).convert("RGB")
        if not args.lean:
            shutil.copyfile(current_path, out / "current" / f"{ep.key}.png")
        rendered[ep.key] = {"current": current}
        cur_size, cur_lines = current_font_size(ep.title, regular) if regular.is_file() else (None, [])
        index.append(f"[{ep.key}] genre={ep.genre} title={ep.title!r} emphasis={ep.emphasis!r}")
        index.append(f"  background (A/B/C): {bg_path} ({bg.width}x{bg.height})")
        index.append(f"  background (R): {old_bg_path}")
        index.append(f"  current: {current_path}  今の型の字の大きさ(見積もり) {cur_size}px 行={cur_lines}")
        for plan in PLANS:
            if plan == "R" or not new_bg:
                img, info = render(plan, ep, old_bg, fonts)
            else:
                img, info = render(plan, ep, bg, fonts, focus=NEW_BG_FOCUS.get(ep.key, (0.78, 0.65)), strong=False)
            path = out / "full" / f"{ep.key}_{plan}.png"
            if not args.lean:
                img.save(path)
            rendered[ep.key][plan] = img
            index.append(f"  {plan}: {path.name} 字の大きさ {info['size']}px 行={info['lines']}"
                         f" (幅 320px では {info['size'] / 4:.0f}px)")
        if cur_size:
            index.append(f"  今の型は幅 320px で {cur_size / 4:.0f}px")
        index.append("")

    # 1. 回ごとの一覧
    for ep in EPISODES:
        g = GENRES[ep.genre]
        items = [("今のサムネイル", rendered[ep.key]["current"])]
        items += [(f"案{p} {PLANS[p].split('(')[0]}({g.label}の型)", rendered[ep.key][p]) for p in PLANS]
        episode_sheet(fonts, items, out / f"1_episode_{ep.key}.jpg")

    # 2. 一覧の大きさ
    columns = {}
    for name in ["current", *PLANS]:
        title = "今の型" if name == "current" else f"案{name} {PLANS[name].split('(')[0]}"
        thumbs = [(ep, rendered[ep.key][name]) for ep in EPISODES]
        col = list_column(fonts, title, thumbs, with_titles=True)
        col.save(out / f"2_list_{name}.jpg", quality=90)
        columns[name] = list_column(fonts, title, thumbs, with_titles=False)
    hstack(list(columns.values())).save(out / "2_list_all.jpg", quality=90)

    # 3. 推奨の案の原寸
    for ep in EPISODES:
        rendered[ep.key][args.recommend].save(out / f"3_recommended_{args.recommend}_{ep.key}.png")

    (out / "index.txt").write_text("\n".join(index) + "\n", encoding="utf-8")
    print("\n".join(index))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
