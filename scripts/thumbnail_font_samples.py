"""サムネイル (genre_panel) の題の字体と、ジャンル札の自作ロゴの見本 (ブリーフ 034)。

本番の既定・描画コードは変えない。描画は main の GenreThumbnailGenerator をそのまま呼び、
この道具の中だけで次を差し替える (モジュールの属性を一時的に入れ替える):
- 題の字体 (panel_font_path)
- 一律の改造 (_draw_spans / stroke_widths): 字体ファイルは書き換えず、描くときに太らせる・角を丸める
- 札 (_draw_tag): 札の形・色は 033 のまま、字だけ自作のロゴにする
- 制作日 (_draw_date) は全部 BIZ UDPゴシック Bold に固定 (題の字体だけを比べるため)

字体ファイルは --cand-dir (無ければ --font-dir) から CANDIDATES のファイル名で探す。
見つからない書体は飛ばして index.txt に「無し」と書く。依存は Pillow・budoux だけ (fontTools は使わない。
収録字数・ライセンスの欄は cmap / name テーブルを標準ライブラリで読む)。

出力 (<out>/):
    1_title_fonts_list.jpg   書体ごとに 4 回分を幅 320px で縦に並べ、全書体を横並び (動画の題・尺の目安つき)
    2_tag_logos.jpg          札の案 (今 + 自作 2〜3 案) を 3 枚ずつ。左は札の拡大、右は幅 320px の見え方
    3_recommended_<回>.png   推奨の組み合わせ (--recommend-font + --recommend-tag) の原寸 4 枚
    4_zoom_kanji.jpg         画数の多い字 (「寝る前の」「加湿器の」) の拡大を全書体で
    index.txt                書体ごとのファイル・大きさ・収録字数・ライセンスの記載・各回の字の大きさと行

例 (Mac):
    /Users/tada/.venvs/arg-test/bin/python scripts/thumbnail_font_samples.py --out .pm/samples/034 \\
        --cand-dir /tmp/arg030_fonts034/fonts --bg-dir /tmp/arg030_thumb033/bg_v2 \\
        --it-bg /tmp/arg030_thumb033/bg_v3/ai_c2.png
"""
from __future__ import annotations

import argparse
import contextlib
import os
import struct
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

V2_PICKS = {"vitd": 3, "ai": 3, "humid": 2, "phone": 1}
AI_TITLE = "AIは1社に絞らない"
AI_EMPHASIS = "1社"


# ---------------------------------------------------------------------------
# 候補の書体
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Candidate:
    key: str
    name: str
    files: tuple  # 探すファイル名 (先に見つかった物)
    source: str  # 入手元
    effect: str = ""  # "" / fat / round (一律の改造)
    base: str = ""  # 改造の元の書体の key


CANDIDATES = [
    Candidate("biz", "BIZ UDPゴシック Bold(今)", ("BIZUDPGothic-Bold.ttf",),
              "https://github.com/googlefonts/morisawa-biz-ud-gothic"),
    Candidate("dela", "Dela Gothic One", ("DelaGothicOne-Regular.ttf",),
              "https://github.com/syakuzen/DelaGothic"),
    Candidate("mplus", "M PLUS 1p Black", ("MPLUS1p-Black.ttf",),
              "https://github.com/coz-m/MPLUS_FONTS"),
    Candidate("zenkaku", "Zen Kaku Gothic Antique Black", ("ZenKakuGothicAntique-Black.ttf",),
              "https://github.com/googlefonts/zen-kakugothic"),
    Candidate("mochiy", "Mochiy Pop One", ("MochiyPopOne-Regular.ttf",),
              "https://github.com/fontdasu/Mochiypop"),
    Candidate("noto", "Noto Sans JP Black", ("NotoSansJP-Black.ttf", "NotoSansJP-Black.otf"),
              "https://github.com/notofonts/noto-cjk"),
    Candidate("rocknroll", "RocknRoll One", ("RocknRollOne-Regular.ttf",),
              "https://github.com/fontworks-fonts/RocknRoll"),
]
EFFECTS = {
    "fat": "一律の改造: 太さを足す (字と同じ色の縁取りを size/90 → size/50。外の角も少し丸くなる)",
    "round": "一律の改造: 角を丸める (字の形を size/70 でぼかして切り直す。内外の角が丸ゴ風に。太さは今のまま)",
}


def find_file(cand: Candidate, dirs: list[Path]) -> Optional[Path]:
    for d in dirs:
        for name in cand.files:
            if d and (d / name).is_file():
                return d / name
    return None


# ---------------------------------------------------------------------------
# 字体ファイルの中身 (標準ライブラリで cmap・maxp・name を読む)
# ---------------------------------------------------------------------------
def _tables(data: bytes) -> dict:
    num = struct.unpack_from(">H", data, 4)[0]
    out = {}
    for i in range(num):
        tag, _c, off, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        out[tag] = (off, length)
    return out


def read_cmap(data: bytes, tables: dict) -> set:
    off = tables[b"cmap"][0]
    _v, n = struct.unpack_from(">HH", data, off)
    subs = []
    for i in range(n):
        pid, eid, sub = struct.unpack_from(">HHI", data, off + 4 + 8 * i)
        subs.append((pid, eid, off + sub))
    chars: set = set()
    for _pid, _eid, so in subs:
        fmt = struct.unpack_from(">H", data, so)[0]
        if fmt == 12:
            ngroups = struct.unpack_from(">I", data, so + 12)[0]
            for g in range(ngroups):
                start, end, gid = struct.unpack_from(">III", data, so + 16 + 12 * g)
                chars.update(range(start, end + 1))
        elif fmt == 4:
            segx2 = struct.unpack_from(">H", data, so + 6)[0]
            seg = segx2 // 2
            ends = struct.unpack_from(f">{seg}H", data, so + 14)
            starts = struct.unpack_from(f">{seg}H", data, so + 16 + segx2)
            deltas = struct.unpack_from(f">{seg}h", data, so + 16 + 2 * segx2)
            ro_pos = so + 16 + 3 * segx2
            ros = struct.unpack_from(f">{seg}H", data, ro_pos)
            for k in range(seg):
                for c in range(starts[k], ends[k] + 1):
                    if c == 0xFFFF:
                        continue
                    if ros[k] == 0:
                        gid = (c + deltas[k]) & 0xFFFF
                    else:
                        addr = ro_pos + 2 * k + ros[k] + 2 * (c - starts[k])
                        gid = struct.unpack_from(">H", data, addr)[0]
                        if gid:
                            gid = (gid + deltas[k]) & 0xFFFF
                    if gid:
                        chars.add(c)
    return chars


def read_names(data: bytes, tables: dict) -> dict:
    """nameID 0 (著作権) / 1 (family) / 5 (版) / 13 (ライセンス) / 14 (ライセンスの URL)。"""
    off = tables[b"name"][0]
    _f, count, so = struct.unpack_from(">HHH", data, off)
    out = {}
    for i in range(count):
        pid, eid, lang, nid, length, stro = struct.unpack_from(">HHHHHH", data, off + 6 + 12 * i)
        if nid not in (0, 1, 5, 13, 14) or nid in out:
            continue
        raw = data[off + so + stro: off + so + stro + length]
        if pid == 3 and lang == 0x409:
            out[nid] = raw.decode("utf-16-be", errors="replace")
    for i in range(count):  # 英語が無ければ他の言語
        pid, eid, lang, nid, length, stro = struct.unpack_from(">HHHHHH", data, off + 6 + 12 * i)
        if nid in (0, 1, 5, 13, 14) and nid not in out and pid == 3:
            out[nid] = data[off + so + stro: off + so + stro + length].decode("utf-16-be", errors="replace")
    return out


def jis_kanji(levels: tuple) -> list[str]:
    """JIS X 0208 の第 1 水準 (16〜47 区) / 第 2 水準 (48〜84 区) の漢字。"""
    rows = {1: range(16, 48), 2: range(48, 85)}
    out = []
    for lv in levels:
        for row in rows[lv]:
            for cell in range(1, 95):
                try:
                    ch = bytes([0xA0 + row, 0xA0 + cell]).decode("euc_jp")
                except UnicodeDecodeError:
                    continue
                if "一" <= ch <= "鿿" or "豈" <= ch <= "﫿":
                    out.append(ch)
    return out


# 常用漢字 (2010) のうち JIS X 0208 に無い字形の 4 字 (JIS X 0213 で入った物)
JOYO_OUTSIDE_0208 = ["\U00020B9F", "塡", "剝", "頰"]
# 2010 年の改定で足された常用漢字 196 字 (第 2 水準の字が多く、ここが欠けやすい)
JOYO_2010 = (
    "挨曖宛嵐畏萎椅彙茨咽淫唄鬱怨媛艶旺岡臆俺苛牙瓦楷潰諧崖蓋骸柿顎葛釜鎌韓玩伎亀毀畿臼嗅巾僅錦惧串窟熊"
    "詣憬稽隙桁拳鍵舷股虎錮勾梗喉乞傲駒頃痕沙挫采塞埼柵刹拶斬恣摯餌鹿\U00020B9F嫉腫呪袖羞蹴憧拭尻芯腎須裾"
    "凄醒脊戚煎羨腺詮箋膳狙遡曽爽痩踪捉遜汰唾堆戴誰旦綻緻酎貼嘲捗椎爪鶴諦溺塡妬賭藤瞳栃頓貪丼那奈梨謎鍋"
    "匂虹捻罵剝箸氾汎阪斑眉膝肘阜訃蔽餅璧蔑哺蜂貌頰睦勃昧枕蜜冥麺冶弥闇喩湧妖瘍沃拉辣藍璃慄侶瞭瑠呂賂弄"
    "籠麓脇"
)


def font_report(path: Path) -> dict:
    data = path.read_bytes()
    t = _tables(data)
    chars = read_cmap(data, t)
    names = read_names(data, t)
    num_glyphs = struct.unpack_from(">H", data, t[b"maxp"][0] + 4)[0]
    j1, j2 = jis_kanji((1,)), jis_kanji((2,))
    return {
        "size_mb": path.stat().st_size / 1e6,
        "glyphs": num_glyphs,
        "chars": len(chars),
        "jis1": (sum(ord(c) in chars for c in j1), len(j1)),
        "jis2": (sum(ord(c) in chars for c in j2), len(j2)),
        "joyo_extra": "".join(c for c in JOYO_OUTSIDE_0208 if ord(c) in chars),
        "joyo2010": (sum(ord(c) in chars for c in JOYO_2010), len(JOYO_2010)),
        "joyo2010_missing": "".join(c for c in JOYO_2010 if ord(c) not in chars),
        "copyright": names.get(0, ""),
        "family": names.get(1, ""),
        "version": names.get(5, ""),
        "license": names.get(13, ""),
        "license_url": names.get(14, ""),
        "chars_set": chars,
    }


# ---------------------------------------------------------------------------
# 一律の改造 (描くときに掛ける。字体ファイルは変えない)
# ---------------------------------------------------------------------------
def _smooth(mask: Image.Image, radius: float) -> Image.Image:
    """ぼかして 128 で切り直す: 外の角が丸まり、内の角が埋まる。"""
    if radius <= 0:
        return mask
    # 128 を真ん中に 96〜160 でなだらかに切る (二値で切ると縁がぎざぎざになる)
    return mask.filter(ImageFilter.GaussianBlur(radius)).point(lambda v: max(0, min(255, (v - 96) * 4)))


def make_draw_spans(effect: str):
    """gt._draw_spans の代わり。縁 → 字の順に、字の形のマスクを作ってから塗る。"""

    def draw_spans(draw, x, baseline, line, emphasis, font, fill, accent, outline, outline_w, fatten):
        img = draw._image
        parts = [(line, False)]
        if emphasis and emphasis in line:
            i = line.index(emphasis)
            parts = [p for p in ((line[:i], False), (emphasis, True), (line[i + len(emphasis):], False)) if p[0]]
        radius = font.size / 70 if effect == "round" else 0
        edge = Image.new("L", img.size, 0)
        ed = ImageDraw.Draw(edge)
        masks = []
        cx = x
        for text, emph in parts:
            ed.text((cx, baseline), text, font=font, fill=255, anchor="ls",
                    stroke_width=outline_w + fatten, stroke_fill=255)
            m = Image.new("L", img.size, 0)
            ImageDraw.Draw(m).text((cx, baseline), text, font=font, fill=255, anchor="ls",
                                   stroke_width=fatten, stroke_fill=255)
            masks.append((_smooth(m, radius), accent if emph else fill))
            cx += font.getlength(text)
        img.paste(outline, mask=_smooth(edge, radius))
        for m, color in masks:
            img.paste(color, mask=m)

    return draw_spans


def effect_stroke_widths(effect: str):
    def widths(size: int) -> tuple[int, int]:
        outline = max(5, size // 18)
        if effect == "fat":
            return outline, max(2, size // 50)
        if effect == "round":
            return outline, max(1, size // 90)
        return outline, max(1, size // 90)

    return widths


# ---------------------------------------------------------------------------
# 札の自作ロゴ (3 枚を同じ作りで)
# ---------------------------------------------------------------------------
TAG_PLANS = {
    "now": "今(033 の札。BIZ UDPゴシック Bold)",
    "T1": "T1 まる太: 字を少し太らせて角を丸める",
    "T2": "T2 斜め段影: 右に傾けて、型の濃い色の影を右下にずらして敷く",
    "T4": "T4 ステッカー: 字は書体のまま白、札の地を型の濃い色にして、札ごと強調色の影を右下にずらす",
}
# 034 v2 (PM 12/6 19:51): T3 二色割りは「IT」が折れた字に見えるので外した
TAG_SCALE = 4  # 札の字は 4 倍の大きさで作って縮める


def _erode(mask: Image.Image, k: int) -> Image.Image:
    for _ in range(k):
        mask = mask.filter(ImageFilter.MinFilter(3))
    return mask


def _grow(mask: Image.Image, k: int) -> Image.Image:
    for _ in range(k):
        mask = mask.filter(ImageFilter.MaxFilter(3))
    return mask


def tag_logo(plan: str, label: str, font_path: Path, color: tuple, dark: tuple, height: int = 58) -> Image.Image:
    """札の字 (RGBA、高さ height px 前後)。plan ごとに同じ作りで 3 つの言葉を描く。"""
    s = 54 * TAG_SCALE
    font = ImageFont.truetype(str(font_path), s)
    pad = s // 2
    w = int(font.getlength(label)) + 2 * pad
    h = int(s * 1.5)
    base = (pad, int(s * 1.12))

    def glyph_mask(stroke: int) -> Image.Image:
        m = Image.new("L", (w, h), 0)
        ImageDraw.Draw(m).text(base, label, font=font, fill=255, anchor="ls", stroke_width=stroke, stroke_fill=255)
        return m

    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if plan == "T1":
        m = _smooth(glyph_mask(s // 45), s / 40)
        layer.paste(color + (255,), mask=m)
    elif plan == "T2":
        shear = 0.21  # 約 12 度
        m = glyph_mask(s // 50)
        m = m.transform((w + int(h * shear), h), Image.Transform.AFFINE, (1, shear, -h * shear, 0, 1, 0),
                        resample=Image.Resampling.BICUBIC)
        layer = Image.new("RGBA", m.size, (0, 0, 0, 0))
        off = s // 18
        shadow = Image.new("L", m.size, 0)
        shadow.paste(m, (off, off))
        # 影は字の中の白い隙間に入らないよう、字の外側だけに敷く
        layer.paste(dark + (255,), mask=ImageChops.subtract(shadow, _grow(m, max(2, s // 60))))
        layer.paste(color + (255,), mask=m)
    else:
        m = glyph_mask(TAG_SCALE)
        layer.paste(color + (255,), mask=m)
    box = layer.getbbox()
    if box:
        layer = layer.crop(box)
    scale = height / layer.height
    if plan in ("now",):
        scale = 1 / TAG_SCALE
    return layer.resize((max(1, round(layer.width * scale)), max(1, round(layer.height * scale))),
                        Image.Resampling.LANCZOS)


def make_draw_tag(plan: str, tag_font: Path, biz_font: Path):
    """gt._draw_tag の代わり。札の形・色・置き場は 033 のまま、字だけ差し替える。"""
    from services.media_processing import genre_thumbnail as gt

    def draw_tag(img, fonts, genre):
        if plan == "now":
            return gt_original["_draw_tag"](img, gt._Fonts(biz_font), genre)
        draw = ImageDraw.Draw(img)
        pad_x, h = 30, 82
        x0, y0 = 36, 32
        if plan == "T4":
            logo = tag_logo(plan, genre.label, tag_font, (255, 255, 255), genre.dark, height=52)
        else:
            logo = tag_logo(plan, genre.label, tag_font, genre.base, genre.dark)
        x1, y1 = x0 + logo.width + pad_x * 2, y0 + h
        bg, edge = (255, 255, 255), genre.dark
        if plan == "T4":
            # 札の形は型ごとのまま、地を濃い色に。札ごと強調色の影を右下にずらす (ステッカー風)
            bg, edge = genre.dark, (255, 255, 255)
            sh = 8
            shadow = [(x0 - 4 + sh, y0 - 4 + sh, x1 + 4 + sh, y1 + 4 + sh)]
            if genre.tag_shape == "pill":
                draw.rounded_rectangle(shadow[0], radius=h // 2 + 4, fill=genre.accent)
            elif genre.tag_shape == "rect":
                draw.rectangle(shadow[0], fill=genre.accent)
            else:
                draw.rounded_rectangle(shadow[0], radius=16, fill=genre.accent)
                draw.polygon([(x0 - 4 + sh, y0 + 2 + sh), ((x0 + x1) / 2 + sh, y0 - 26 - 6 + sh),
                              (x1 + 4 + sh, y0 + 2 + sh)], fill=genre.accent)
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
        inner_h = h - (10 if genre.tag_shape == "rect" else 0)
        img.paste(logo, (int((x0 + x1 - logo.width) / 2), int(y0 + (inner_h - logo.height) / 2) + 1), logo)

    return draw_tag


gt_original: dict = {}


@contextlib.contextmanager
def patched(title_font: Path, effect: str, tag_plan: str, tag_font: Path, biz_font: Path):
    from services.media_processing import genre_thumbnail as gt

    names = ("panel_font_path", "_draw_spans", "stroke_widths", "_draw_tag", "_draw_date")
    for n in names:
        gt_original.setdefault(n, getattr(gt, n))
    gt.panel_font_path = lambda: title_font
    gt.stroke_widths = effect_stroke_widths(effect)
    if effect:
        gt._draw_spans = make_draw_spans(effect)
    gt._draw_tag = make_draw_tag(tag_plan, tag_font, biz_font)
    gt._draw_date = lambda img, fonts, date: gt_original["_draw_date"](img, gt._Fonts(biz_font), date)
    try:
        yield gt
    finally:
        for n in names:
            setattr(gt, n, gt_original[n])


# ---------------------------------------------------------------------------
def episodes():
    import thumbnail_style_samples as samples

    out = []
    for ep in samples.EPISODES:
        if ep.key == "ai":
            ep = replace(ep, title=AI_TITLE, emphasis=AI_EMPHASIS)
        out.append(ep)
    return out


def first_line_box(gt, info: dict, font_path: Path) -> tuple:
    """1 行目の字の範囲 (render_genre_panel と同じ計算)。"""
    size, lines = info["size"], info["lines"]
    x0, y0, x1, y1 = gt.TEXT_BOX
    outline, fatten = gt.stroke_widths(size)
    pitch = int(size * gt.LINE_PITCH)
    block_h = pitch * (len(lines) - 1) + size
    top = y0 + (y1 - y0 - block_h) // 2
    width = ImageFont.truetype(str(font_path), size).getlength(lines[0])
    return (x0 - 6, top - 8, min(x1 + 10, int(x0 + 2 * (outline + fatten) + width + 12)), top + int(size * 1.12))


def text_bar(fonts, text: str, width: int, h: int = 44, size: int = 26, bg=(24, 24, 24), fg=(240, 240, 240)):
    bar = Image.new("RGB", (width, h), bg)
    ImageDraw.Draw(bar).text((10, h // 2), text, font=fonts.get(size), fill=fg, anchor="lm")
    return bar


def vstack(images: list[Image.Image], gap: int = 8, bg=(0, 0, 0)) -> Image.Image:
    w = max(i.width for i in images)
    out = Image.new("RGB", (w, sum(i.height for i in images) + gap * (len(images) - 1)), bg)
    y = 0
    for img in images:
        out.paste(img, (0, y))
        y += img.height + gap
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--font-dir", type=Path, default=Path("/Users/tada/radio-fonts"),
                        help="今の字体 (BIZUDPGothic-Bold.ttf) のある所")
    parser.add_argument("--cand-dir", type=Path, default=None, help="候補の字体ファイルを置いた所")
    parser.add_argument("--bg-dir", type=Path, default=Path("/tmp/arg030_thumb033/bg_v2"))
    parser.add_argument("--it-bg", type=Path, default=Path("/tmp/arg030_thumb033/bg_v3/ai_c2.png"))
    parser.add_argument("--effect-base", default="",
                        help="一律の改造を掛ける書体の key (既定: 見つかった候補のうち dela → mplus → biz の順)")
    parser.add_argument("--tag-font", default="", help="札の自作ロゴの元にする書体の key (既定は --effect-base と同じ)")
    parser.add_argument("--recommend-font", default="", help="推奨の題の書体の key (改造は <key>+fat の形)")
    parser.add_argument("--recommend-tag", default="T1")
    parser.add_argument("--effects", default="fat,round", help="一律の改造 (fat / round をカンマで)")
    parser.add_argument("--tag-plans", default="T1,T2,T4", help="札の案 (書体ごとに並べる)")
    args = parser.parse_args(argv)

    import thumbnail_style_samples as samples

    biz = args.font_dir / "BIZUDPGothic-Bold.ttf"
    if not biz.is_file():
        raise SystemExit(f"{biz} がありません")
    os.environ.setdefault("ARG_FONT_DIR", str(args.font_dir))
    ui = samples.Fonts(biz)
    dirs = [d for d in (args.cand_dir, args.font_dir) if d]

    found: dict[str, tuple[Candidate, Path]] = {}
    index = ["# 034 題の字体と札の自作ロゴの見本", ""]
    missing = []
    for cand in CANDIDATES:
        path = find_file(cand, dirs)
        if path is None:
            missing.append(cand)
            continue
        found[cand.key] = (cand, path)
    base_key = args.effect_base or next(k for k in ("dela", "mplus", "biz") if k in found)
    tag_key = args.tag_font or base_key
    variants = [c for c, _ in found.values()]
    for eff in [e for e in args.effects.split(",") if e]:
        c, _p = found[base_key]
        variants.append(Candidate(f"{base_key}+{eff}", f"{c.name} + {'太さ' if eff == 'fat' else '角丸'}",
                                  c.files, c.source, effect=eff, base=base_key))
    rec_key = args.recommend_font or base_key

    # 書体の調べ
    index.append("## 書体")
    for key, (cand, path) in found.items():
        r = font_report(path)
        index += [
            f"[{key}] {cand.name}: {path} ({r['size_mb']:.1f} MB)",
            f"  family={r['family']!r} version={r['version']!r}",
            f"  グリフ {r['glyphs']} / 文字 {r['chars']} / JIS 第1水準 {r['jis1'][0]}/{r['jis1'][1]} "
            f"/ 第2水準 {r['jis2'][0]}/{r['jis2'][1]} / 常用で 0208 外の 4 字のうち {r['joyo_extra'] or 'なし'}",
            f"  2010 年に足された常用漢字 {r['joyo2010'][0]}/{r['joyo2010'][1]}"
            + (f" 欠け: {r['joyo2010_missing']}" if r["joyo2010_missing"] else ""),
            f"  著作権: {r['copyright']}",
            f"  Reserved Font Name: {'有り' if 'Reserved Font Name' in r['copyright'] + r['license'] else '記載なし'}",
            f"  ライセンス: {r['license'][:300]}",
            f"  ライセンス URL: {r['license_url']}",
            f"  入手元: {cand.source}",
        ]
    for cand in missing:
        index.append(f"[{cand.key}] {cand.name}: 無し ({' / '.join(cand.files)} が {', '.join(map(str, dirs))} に無い)")
    index += ["", f"一律の改造の元: {base_key} / 札の自作ロゴの元: {tag_key}", ""]

    eps = episodes()
    bgs = {ep.key: (args.it_bg if ep.key == "ai" and args.it_bg.is_file()
                    else args.bg_dir / f"{ep.key}_c{V2_PICKS[ep.key]}.png") for ep in eps}
    args.out.mkdir(parents=True, exist_ok=True)
    tmp = args.out / "_tmp.png"

    def render(ep, var: Candidate, tag_plan: str, out_path: Path, tag_font_key: str = ""
               ) -> tuple[Image.Image, dict, tuple]:
        title_font = found[var.base or var.key][1]
        tag_font = found[tag_font_key or tag_key][1]
        with patched(title_font, var.effect, tag_plan, tag_font, biz) as gt:
            gen = gt.GenreThumbnailGenerator()
            gen.generate(title=ep.video_title, background_path=bgs[ep.key], output_path=out_path,
                         thumbnail_title=ep.title, genre=ep.genre, emphasis=ep.emphasis, date=ep.date)
            box = first_line_box(gt, gen.last_info, title_font)
        return Image.open(out_path).convert("RGB"), gen.last_info, box

    # 1. 書体ごとの一覧
    index.append("## 題の字体 (札は今のまま)")
    columns, zooms = [], []
    for var in variants:
        thumbs, sizes, zoom_row = [], [], []
        index.append(f"[{var.key}] {var.name}" + (f" — {EFFECTS[var.effect]}" if var.effect else ""))
        for ep in eps:
            img, info, box = render(ep, var, "now", tmp)
            thumbs.append((ep, img))
            sizes.append(info["size"])
            index.append(f"  {ep.key} {ep.title!r} {info['size']}px (幅 320px で {info['size'] / 4:.1f}px) "
                         f"行={info['lines']}")
            if ep.key in ("phone", "humid"):
                zoom_row.append(img.crop(box))
        # 見出しは書体名だけ (字の大きさは index.txt)。長いと列からはみ出る
        columns.append(samples.list_column(ui, var.name, thumbs, with_titles=True))
        zh = 230
        crops = [c.resize((round(c.width * zh / c.height), zh), Image.Resampling.LANCZOS) for c in zoom_row]
        row = samples.hstack(crops, gap=12, bg=(24, 24, 24))
        zooms.append(vstack([text_bar(ui, var.name, row.width), row], gap=0))
    samples.hstack(columns).save(args.out / "1_title_fonts_list.jpg", quality=88)
    vstack(zooms, gap=10, bg=(60, 60, 60)).save(args.out / "4_zoom_kanji.jpg", quality=90)
    index.append("")

    # 2. 札の案: 書体ごとに 1 段、案 (plan) ごとに 健康・IT・くらし の 3 枚 (札の字は題と同じ書体)
    plans = [p for p in args.tag_plans.split(",") if p]
    index.append("## 札の案 (書体ごとに 1 段。左から " + " / ".join(f"{p} 健康・IT・くらし" for p in plans) + ")")
    index += [f"  {p}: {TAG_PLANS[p]}" for p in ["now", *plans]]
    rows = []
    tag_eps = {g: next(e for e in eps if e.genre == g) for g in ("health", "it", "life")}
    tag_rows = [("now", next(v for v in variants if v.key == "biz"), ["now"])]
    tag_rows += [(v.key, v, plans) for v in variants if not v.effect]
    cw, ch = 330, 136
    for key, var, row_plans in tag_rows:
        crops = []
        for plan in row_plans:
            for g in ("health", "it", "life"):
                img, _info, _box = render(tag_eps[g], var, plan, tmp, tag_font_key=var.key)
                crops.append(img.crop((0, 0, cw, ch)))
        row = samples.hstack(crops, gap=6, bg=(24, 24, 24))
        name = TAG_PLANS["now"] if key == "now" else f"{var.name}: " + " / ".join(plans)
        rows.append(vstack([text_bar(ui, name, max(row.width, 900), h=46, size=28), row], gap=0))
    vstack(rows, gap=12, bg=(60, 60, 60)).save(args.out / "2_tag_logos.jpg", quality=90)
    index.append("")

    # 3. 推奨の原寸 (札の字も題と同じ書体)
    rec = next(v for v in variants if v.key == rec_key)
    index.append(f"## 推奨: 題 {rec.name} + 札 {TAG_PLANS[args.recommend_tag]}")
    for ep in eps:
        _img, info, _box = render(ep, rec, args.recommend_tag, args.out / f"3_recommended_{ep.key}.png",
                                  tag_font_key=rec.base or rec.key)
        index.append(f"  3_recommended_{ep.key}.png {info['size']}px 行={info['lines']} 背景={bgs[ep.key]}")
    tmp.unlink(missing_ok=True)

    (args.out / "index.txt").write_text("\n".join(index) + "\n", encoding="utf-8")
    print("\n".join(index))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
