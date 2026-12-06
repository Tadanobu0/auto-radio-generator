"""サムネイルの型 genre_panel (ブリーフ 033、PM 12/6 17:25 決定)。

video_renderer.thumbnail_style が "genre_panel" のときだけ使う (既定 "legacy" は ThumbnailGenerator のまま)。

- 型 (台本の metadata.thumbnail_genre): health (健康・橙) / it (IT・濃い青) / life (くらし・緑)。
  無い・知らない値は life。色・札の形と文字・背景の見た目の 3 つを揃えて変える
- 左 6 割を型の色で塗り (色面)、題を 1〜3 行で色面いっぱいに一番大きく置く。強調の 1 語
  (metadata.thumbnail_emphasis、題に含まれなければ無し) だけ色を変える
- 右の面に背景を貼る。背景は縦長 (既定 832x1024) で主役を真ん中に作り、縮めて貼る
- 左上に型の札、右上の隅に小さく灰色の制作日。右下 (YouTube の尺の表示) には何も置かない

見本は scripts/thumbnail_style_samples.py の --v2 (render_v2) で、ここはその描画を移した物。
v2 からの直し: 字を太らせる縁を 1/40 → 1/90 (画数の多い字の中が潰れていた)。

034 (PM 12/6 20:43): 題の字体 (video_renderer.thumbnail_title_font、ARG_FONT_DIR からのファイル名) と
札の作り (thumbnail_tag_style: plain | sticker) を選べるようにした。既定は空・plain で 033 のまま。
字体が無い・題の字が字体に無い時は、その回は書き出しの字体で描く。制作日はいつも書き出しの字体。
"""
from __future__ import annotations

import logging
import os
import struct
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

logger = logging.getLogger(__name__)

STYLE_LEGACY = "legacy"
STYLE_GENRE_PANEL = "genre_panel"

W, H = 1280, 720

# 札の作り (034、video_renderer.thumbnail_tag_style)
TAG_PLAIN = "plain"  # 033 の札 (白地に型の色の字、書き出しの字体)
TAG_STICKER = "sticker"  # 地を型の濃い色・字は題の字体の白・札ごと強調色の影
TAG_STYLES = (TAG_PLAIN, TAG_STICKER)


@dataclass(frozen=True)
class Genre:
    key: str
    label: str
    base: tuple  # 札・色面の色
    dark: tuple  # 縁の色
    accent: tuple  # 強調の 1 語
    tag_shape: str  # pill / rect / tab


GENRES = {
    "health": Genre("health", "健康", (238, 98, 24), (74, 26, 4), (255, 226, 60), "pill"),
    "it": Genre("it", "IT", (22, 82, 214), (4, 12, 38), (70, 228, 255), "rect"),
    "life": Genre("life", "くらし", (34, 150, 92), (8, 46, 28), (190, 255, 120), "tab"),
}
DEFAULT_GENRE = "life"

# 背景の型の見た目 (サムネイル背景のプロンプトの「主役の後ろ」と「光」)。IT の画面は暗いガラス (033 の直し)
GENRE_LOOK = {
    "health": dict(
        surface="a plain bright warm white wall lit by soft morning sun",
        light="Bright, airy, warm sunlight with gentle orange and peach tones, high key",
    ),
    "it": dict(
        surface="a plain dark navy blue wall in deep shadow",
        light=(
            "Dark low-key scene with a soft cool blue rim light from behind and deep blacks; "
            "any screen is dark glass with only a faint dim blue sheen, never bright or white"
        ),
    ),
    "life": dict(
        surface="a plain light sage green painted wall in a tidy living room",
        light="Soft even daylight, fresh calm green and natural wood tones",
    ),
}

PANEL_RATIO = 0.62  # 色面の幅
LINE_PITCH = 1.10  # 行送り (字の大きさに対する比)
# 札 (下端 y=114) の下から下端の手前まで。右は色面の斜めの境目 (上で x=823、下で x=733) の手前の x=716。
# 文字の塊は上下の真ん中に置くので、いちばん下の行でも境目まで 20px 以上空く
TEXT_BOX = (36, 132, 716, H - 30)
MAX_LINES = 3


def normalize_genre(value: Optional[str]) -> str:
    """台本の thumbnail_genre → 型のキー。無い・知らない値は life。"""
    key = (value or "").strip().lower()
    return key if key in GENRES else DEFAULT_GENRE


def normalize_emphasis(title: str, value: Optional[str]) -> str:
    """強調の語。題に含まれなければ "" (強調なし)。"""
    word = (value or "").strip()
    return word if word and word in (title or "") else ""


def panel_fields_from_verified_script(vs) -> dict:
    """VerifiedScript (または None) → {"genre", "emphasis"}。サムネイルの段へ運ぶ値。"""
    meta = getattr(vs, "metadata", None)
    title = getattr(meta, "thumbnail_title", "") or ""
    return {
        "genre": normalize_genre(getattr(meta, "thumbnail_genre", None)),
        "emphasis": normalize_emphasis(title, getattr(meta, "thumbnail_emphasis", None)),
    }


# ---------------------------------------------------------------------------
# 題の分け方 (1〜3 行、文節優先、字の種類の変わり目とて形の後でも切る)
# ---------------------------------------------------------------------------
_NO_LINE_START = "ー・、。？！?!）」ぁぃぅぇぉっゃゅょァィゥェォッャュョ"


def _kind(ch: str) -> str:
    if ch.isascii() and ch.isalnum():
        return "latin"
    if "゠" <= ch <= "ヿ":
        return "kata"
    return "other"


def cut_points(title: str) -> tuple[set, set]:
    """(文節の切れ目, 文節以外で切ってよい所)。"""
    from budoux import load_default_japanese_parser

    budoux_cuts, pos = set(), 0
    for chunk in load_default_japanese_parser().parse(title)[:-1]:
        pos += len(chunk)
        budoux_cuts.add(pos)
    # 字の種類の変わり目 (「冬の|ビタミンD|足りてる？」)。カタカナと英数の間は語の中なので切らない
    class_cuts = {
        i for i in range(1, len(title))
        if _kind(title[i - 1]) != _kind(title[i])
        and title[i] not in _NO_LINE_START
        and {_kind(title[i - 1]), _kind(title[i])} != {"latin", "kata"}
    }
    # て形の後 (「決めなくて|いい」)。BudouX が 1 つの文節にまとめる所
    te_cuts = {
        i for i in range(2, len(title) - 1)
        if title[i - 1] in "てで" and "぀" <= title[i] <= "ゟ" and title[i] not in _NO_LINE_START
    }
    return budoux_cuts, class_cuts | te_cuts


def stroke_widths(size: int) -> tuple[int, int]:
    """(縁の太さ, 字を太らせる幅)。太らせる幅は v2 の 1/40 から 1/90 に減らした (033 の直し)。"""
    return max(5, size // 18), max(1, size // 90)


class _Fonts:
    def __init__(self, path: Optional[Path]):
        self.path = path
        self._cache: dict[int, ImageFont.FreeTypeFont] = {}

    def get(self, size: int):
        if size not in self._cache:
            if self.path is not None:
                self._cache[size] = ImageFont.truetype(str(self.path), size)
            else:
                self._cache[size] = ImageFont.load_default(size)
        return self._cache[size]


def fit_size(fonts: _Fonts, lines: list[str], max_w: int, max_h: int) -> int:
    """縁を含めて箱に収まる一番大きい字の大きさ。"""
    for size in range(240, 59, -2):
        font = fonts.get(size)
        outline, fatten = stroke_widths(size)
        pad = 2 * (outline + fatten)
        width = max(font.getlength(line) for line in lines) + pad
        height = size * (LINE_PITCH * (len(lines) - 1) + 1) + pad
        if width <= max_w and height <= max_h:
            return size
    return 60


def layout_title(title: str, fonts: _Fonts, max_w: int, max_h: int) -> tuple[list[str], int]:
    """1〜3 行の分け方のうち、字が一番大きくなる物 (lines, size)。

    文節の切れ目を優先し、それ以外の切れ目は字が 1 割以上大きくなるときだけ使う。
    1 字だけの行は作らない。大きさが同じなら行の少ない方。
    """
    budoux_cuts, extra_cuts = cut_points(title)

    def best(cuts: set):
        result = None
        for n in range(1, MAX_LINES + 1):
            for chosen in combinations(sorted(cuts), n - 1):
                edges = [0, *chosen, len(title)]
                lines = [title[a:b] for a, b in zip(edges, edges[1:])]
                if n > 1 and min(len(line) for line in lines) < 2:
                    continue
                size = fit_size(fonts, lines, max_w, max_h)
                if result is None or size > result[1]:
                    result = (lines, size)
        return result

    by_budoux = best(budoux_cuts)
    by_all = best(budoux_cuts | extra_cuts)
    if by_all[1] >= by_budoux[1] * 1.1:
        return by_all
    return by_budoux


# ---------------------------------------------------------------------------
# 描画
# ---------------------------------------------------------------------------
def _cover(img: Image.Image, w: int, h: int) -> Image.Image:
    """w x h を埋めるように拡大縮小し、真ん中を切る。"""
    scale = max(w / img.width, h / img.height)
    big = img.resize((max(w, round(img.width * scale)), max(h, round(img.height * scale))), Image.Resampling.LANCZOS)
    left = (big.width - w) // 2
    top = (big.height - h) // 2
    return big.crop((left, top, left + w, top + h))


def _draw_spans(draw, x, baseline, line, emphasis, font, fill, accent, outline, outline_w, fatten):
    parts = [(line, False)]
    if emphasis and emphasis in line:
        i = line.index(emphasis)
        parts = [p for p in ((line[:i], False), (emphasis, True), (line[i + len(emphasis):], False)) if p[0]]
    cx = x
    for text, _emph in parts:
        draw.text((cx, baseline), text, font=font, fill=outline, anchor="ls",
                  stroke_width=outline_w + fatten, stroke_fill=outline)
        cx += font.getlength(text)
    cx = x
    for text, emph in parts:
        color = accent if emph else fill
        draw.text((cx, baseline), text, font=font, fill=color, anchor="ls", stroke_width=fatten, stroke_fill=color)
        cx += font.getlength(text)


def _draw_tag(img: Image.Image, fonts: _Fonts, genre: Genre) -> None:
    """左上の札 (白地に型の色の字)。形も型ごと: 健康 = 丸 / IT = 角 / くらし = 屋根。"""
    draw = ImageDraw.Draw(img)
    font = fonts.get(54)
    pad_x, h = 30, 82
    x0, y0 = 36, 32
    x1, y1 = x0 + font.getlength(genre.label) + pad_x * 2, y0 + h
    bg, fg, edge = (255, 255, 255), genre.base, genre.dark
    if genre.tag_shape == "pill":
        draw.rounded_rectangle((x0 - 4, y0 - 4, x1 + 4, y1 + 4), radius=h // 2 + 4, fill=edge)
        draw.rounded_rectangle((x0, y0, x1, y1), radius=h // 2, fill=bg)
    elif genre.tag_shape == "rect":
        draw.rectangle((x0 - 4, y0 - 4, x1 + 4, y1 + 4), fill=edge)
        draw.rectangle((x0, y0, x1, y1), fill=bg)
        draw.rectangle((x0, y1 - 10, x1, y1), fill=genre.base)
    else:
        roof = 26
        draw.rounded_rectangle((x0 - 4, y0 - 4, x1 + 4, y1 + 4), radius=16, fill=edge)
        draw.polygon([(x0 - 4, y0 + 2), ((x0 + x1) / 2, y0 - roof - 6), (x1 + 4, y0 + 2)], fill=edge)
        draw.rounded_rectangle((x0, y0, x1, y1), radius=14, fill=bg)
        draw.polygon([(x0 + 2, y0 + 4), ((x0 + x1) / 2, y0 - roof), (x1 - 2, y0 + 4)], fill=bg)
    draw.text(((x0 + x1) / 2, (y0 + y1) / 2 + 2), genre.label, font=font, fill=fg, anchor="mm",
              stroke_width=1, stroke_fill=fg)


def _sticker_label(fonts: _Fonts, label: str, height: int = 52) -> Image.Image:
    """札 sticker の字 (白、RGBA)。4 倍の大きさで描いて字の高さを height px に揃える (034 の見本 T4 と同じ)。"""
    scale = 4
    font = fonts.get(54 * scale)
    w = int(font.getlength(label)) + 54 * scale
    h = int(54 * scale * 1.5)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).text((54 * scale // 2, int(54 * scale * 1.12)), label, font=font, fill=255, anchor="ls",
                              stroke_width=scale, stroke_fill=255)
    box = mask.getbbox() or (0, 0, w, h)
    mask = mask.crop(box)
    ratio = height / mask.height
    mask = mask.resize((max(1, round(mask.width * ratio)), height), Image.Resampling.LANCZOS)
    layer = Image.new("RGBA", mask.size, (255, 255, 255, 0))
    layer.putalpha(mask)
    return layer


def _draw_tag_sticker(img: Image.Image, fonts: _Fonts, genre: Genre) -> None:
    """札 sticker (034): 形は型ごとのまま、地を型の濃い色・縁を白に。字は書体のまま白。
    札ごと強調色の影を右下にずらす。"""
    draw = ImageDraw.Draw(img)
    logo = _sticker_label(fonts, genre.label)
    pad_x, h = 30, 82
    x0, y0 = 36, 32
    x1, y1 = x0 + logo.width + pad_x * 2, y0 + h
    bg, edge, sh, roof = genre.dark, (255, 255, 255), 8, 26
    shadow = (x0 - 4 + sh, y0 - 4 + sh, x1 + 4 + sh, y1 + 4 + sh)
    if genre.tag_shape == "pill":
        draw.rounded_rectangle(shadow, radius=h // 2 + 4, fill=genre.accent)
        draw.rounded_rectangle((x0 - 4, y0 - 4, x1 + 4, y1 + 4), radius=h // 2 + 4, fill=edge)
        draw.rounded_rectangle((x0, y0, x1, y1), radius=h // 2, fill=bg)
    elif genre.tag_shape == "rect":
        draw.rectangle(shadow, fill=genre.accent)
        draw.rectangle((x0 - 4, y0 - 4, x1 + 4, y1 + 4), fill=edge)
        draw.rectangle((x0, y0, x1, y1), fill=bg)
        draw.rectangle((x0, y1 - 10, x1, y1), fill=genre.base)
    else:
        draw.rounded_rectangle(shadow, radius=16, fill=genre.accent)
        draw.polygon([(x0 - 4 + sh, y0 + 2 + sh), ((x0 + x1) / 2 + sh, y0 - roof - 6 + sh),
                      (x1 + 4 + sh, y0 + 2 + sh)], fill=genre.accent)
        draw.rounded_rectangle((x0 - 4, y0 - 4, x1 + 4, y1 + 4), radius=16, fill=edge)
        draw.polygon([(x0 - 4, y0 + 2), ((x0 + x1) / 2, y0 - roof - 6), (x1 + 4, y0 + 2)], fill=edge)
        draw.rounded_rectangle((x0, y0, x1, y1), radius=14, fill=bg)
        draw.polygon([(x0 + 2, y0 + 4), ((x0 + x1) / 2, y0 - roof), (x1 - 2, y0 + 4)], fill=bg)
    inner_h = h - (10 if genre.tag_shape == "rect" else 0)
    img.paste(logo, (int((x0 + x1 - logo.width) / 2), int(y0 + (inner_h - logo.height) / 2) + 1), logo)


def _draw_date(img: Image.Image, fonts: _Fonts, date: str) -> Image.Image:
    """制作日: 右上の隅に小さく灰色で (目立つ色は使わない)。"""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font = fonts.get(30)
    x1, y0 = W - 22, 20
    x0, y1 = x1 - font.getlength(date) - 24, y0 + 44
    draw.rounded_rectangle((x0, y0, x1, y1), radius=8, fill=(0, 0, 0, 110))
    draw.text(((x0 + x1) / 2, (y0 + y1) / 2 + 1), date, font=font, fill=(225, 225, 225, 230), anchor="mm")
    return Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")


def render_genre_panel(
    title: str,
    background: Image.Image,
    genre: Optional[str],
    emphasis: Optional[str],
    date: str,
    font_path: Optional[Path],
    title_font_path: Optional[Path] = None,
    tag_style: str = TAG_PLAIN,
) -> tuple[Image.Image, dict]:
    """1280x720 のサムネイルと {lines, size, genre, emphasis, title_font, missing_chars, tag_style}。

    font_path は書き出しの字体 (制作日・plain の札)。title_font_path (034) があれば題をその字体で描く。
    題の字がその字体に無ければ、その回は題も font_path で描く (missing_chars に無かった字)。
    tag_style "sticker" の札の字は題の字体 (札の言葉の字が無ければ font_path)。
    """
    g = GENRES[normalize_genre(genre)]
    word = normalize_emphasis(title, emphasis)
    fonts = _Fonts(font_path)
    missing = missing_chars(title_font_path, title) if title_font_path is not None else ""
    if missing:
        logger.warning(f"genre_panel: {title_font_path.name} に無い字 {missing!r} があるため、"
                       f"この題は {font_path.name if font_path else 'Pillow の既定'} で描きます")
    use_title_font = title_font_path is not None and not missing
    title_fonts = _Fonts(title_font_path) if use_title_font else fonts
    style = tag_style if tag_style in TAG_STYLES else TAG_PLAIN
    if style != tag_style:
        logger.warning(f"genre_panel: 知らない thumbnail_tag_style={tag_style!r} のため plain で描きます")
    panel_w = int(W * PANEL_RATIO)
    x_left = panel_w - 60 - 10  # 斜めの境目のいちばん左 (下端) より少し左から
    right = _cover(background.convert("RGB"), W - x_left, H)
    img = Image.new("RGB", (W, H), g.base)
    img.paste(ImageEnhance.Color(right).enhance(1.08), (x_left, 0))
    draw = ImageDraw.Draw(img)
    draw.polygon([(0, 0), (panel_w + 30, 0), (panel_w - 60, H), (0, H)], fill=g.base)
    draw.line([(panel_w + 30, 0), (panel_w - 60, H)], fill=g.dark, width=10)

    x0, y0, x1, y1 = TEXT_BOX
    lines, size = layout_title(title, title_fonts, x1 - x0, y1 - y0)
    font = title_fonts.get(size)
    outline, fatten = stroke_widths(size)
    pitch = int(size * LINE_PITCH)
    block_h = pitch * (len(lines) - 1) + size
    top = y0 + (y1 - y0 - block_h) // 2
    for i, line in enumerate(lines):
        baseline = top + i * pitch + int(size * 0.88)
        _draw_spans(draw, x0 + outline + fatten, baseline, line, word, font, (255, 255, 255), g.accent,
                    g.dark, outline, fatten)
    if style == TAG_STICKER:
        # 札の字は題の字体 (題で戻っても、札の言葉の字があれば題の字体のまま)
        tag_ok = title_font_path is not None and not missing_chars(title_font_path, g.label)
        _draw_tag_sticker(img, _Fonts(title_font_path) if tag_ok else fonts, g)
    else:
        _draw_tag(img, fonts, g)
    img = _draw_date(img, fonts, date)
    return img, {
        "lines": lines, "size": size, "genre": g.key, "emphasis": word,
        "title_font": (title_font_path.name if use_title_font else (font_path.name if font_path else None)),
        "missing_chars": missing, "tag_style": style,
    }


def missing_chars(font_path: Path, text: str) -> str:
    """text のうち font_path の cmap に無い字 (空白・改行は見ない)。読めない字体は全部無い扱い。"""
    from services import render_fonts

    try:
        chars = render_fonts.read_font_chars(Path(font_path))
    except (OSError, ValueError, struct.error) as e:
        logger.warning(f"genre_panel: {font_path} の cmap を読めません: {e}")
        return "".join(dict.fromkeys(ch for ch in text if not ch.isspace()))
    return "".join(dict.fromkeys(ch for ch in text if not ch.isspace() and ord(ch) not in chars))


def resolve_title_font(name: Optional[str]) -> Optional[Path]:
    """video_renderer.thumbnail_title_font (ARG_FONT_DIR からのファイル名) → Path。

    空なら None (書き出しの字体で描く)。ARG_FONT_DIR が無い・ファイルが無い時も None で WARN。
    """
    from services import render_fonts

    name = (name or "").strip()
    if not name:
        return None
    font_dir = os.environ.get(render_fonts.ENV_FONT_DIR, "").strip()
    if not font_dir:
        logger.warning(f"genre_panel: {render_fonts.ENV_FONT_DIR} が無いため題の字体 {name} を使えません。"
                       "書き出しの字体で描きます")
        return None
    path = Path(font_dir).expanduser() / name
    if not path.is_file():
        logger.warning(f"genre_panel: 題の字体 {path} がありません。書き出しの字体で描きます")
        return None
    return path


def panel_font_path() -> Optional[Path]:
    """題の字体: 書き出しの字体 (ARG_FONT_DIR) の Bold、無ければ Regular。既定 (Meiryo) は meiryob。"""
    from services import render_fonts

    font = render_fonts.active_font()
    for path in (font.bold, font.regular):
        if path is not None and Path(path).is_file():
            return Path(path)
    logger.warning("genre_panel: no font file found; using Pillow's default font")
    return None


class GenreThumbnailGenerator:
    """genre_panel のサムネイルを書く (ThumbnailGenerator.generate と同じ使い方)。"""

    def generate(
        self,
        title: str,
        background_path: Path,
        output_path: Path,
        thumbnail_title: str = "",
        genre: Optional[str] = None,
        emphasis: Optional[str] = None,
        date: Optional[str] = None,
        title_font: str = "",
        tag_style: str = TAG_PLAIN,
    ) -> Path:
        """title_font / tag_style は video_renderer.thumbnail_title_font / thumbnail_tag_style (034)。"""
        display = thumbnail_title or title
        with Image.open(background_path) as bg:
            img, info = render_genre_panel(
                display, bg, genre, emphasis, date or datetime.now().strftime("%Y.%m.%d"), panel_font_path(),
                title_font_path=resolve_title_font(title_font), tag_style=tag_style or TAG_PLAIN,
            )
        info["title_font_requested"] = (title_font or "").strip()
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(output_path, "PNG")
        logger.info(
            f"genre_panel thumbnail: {output_path.name} genre={info['genre']} emphasis={info['emphasis']!r} "
            f"lines={info['lines']} size={info['size']}px font={info['title_font']} tag={info['tag_style']}"
        )
        self.last_info = info
        return output_path
