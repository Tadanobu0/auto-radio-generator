"""034 v3: 題の字体 (Mochiy Pop One) と札 sticker を本番の経路で描いて確かめる (ブリーフ 034、PM 12/6 20:43)。

- 書体の置き場を --stage に作る (~/radio-fonts の BIZ UDPゴシック Regular / Bold の写し + Mochiy Pop One +
  OFL-MochiyPopOne.txt)。ARG_FONT_DIR をそこに向ける (本番の ~/radio-fonts と同じ形)
- 設定は config/mac_render.overlay.yaml + config/thumbnail_panel.overlay.yaml (本番の書き出しと同じ重ね方)
- 描画は workflow._generate_thumbnail_assets (背景は thumbnail_bg_override で 033 の v2 と同じ物を渡す)
- 出力 (<out>/):
    v3_<回>.png            本番の経路で描いた原寸
    compare_list.jpg       幅 320px で「v2 の推奨 (見本の道具) / v3 (本番の経路)」を並べた一覧
    fallback.jpg           字が無い時の戻り: M PLUS 1p Black (第 2 水準が欠ける) で「薔薇」の題 → BIZ に戻る、
                           同じ字体で欠けの無い題、Mochiy で「𠮟」の題 (Mochiy には有る)
    index.txt              字の大きさ・行・字体・札・処理ログ

例 (Mac):
    /Users/tada/.venvs/arg-test/bin/python scripts/thumbnail_title_font_v3.py --out .pm/samples/034/v3
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

V2_PICKS = {"vitd": 3, "ai": 3, "humid": 2, "phone": 1}
OVERLAY = "config/mac_render.overlay.yaml,config/thumbnail_panel.overlay.yaml"


class Log:
    def __init__(self):
        self.lines = []

    def log(self, message):
        self.lines.append(message)


def stage_fonts(font_dir: Path, dl: Path, stage: Path, extra: list[str]) -> None:
    stage.mkdir(parents=True, exist_ok=True)
    for name in ("BIZUDPGothic-Regular.ttf", "BIZUDPGothic-Bold.ttf"):
        shutil.copyfile(font_dir / name, stage / name)
    shutil.copyfile(dl / "MochiyPopOne-Regular.ttf", stage / "MochiyPopOne-Regular.ttf")
    ofl = (dl / "OFL.txt").read_text(encoding="utf-8")
    if "Mochiypop" not in ofl.splitlines()[0]:
        raise SystemExit(f"{dl / 'OFL.txt'} が Mochiy Pop One の物ではない (arg-font-fetch mochiypopone OFL.txt で取り直す)")
    (stage / "OFL-MochiyPopOne.txt").write_text(ofl, encoding="utf-8")
    for name in extra:
        shutil.copyfile(dl / name, stage / name)


async def draw(config, out_base: Path, bg: Path, title: str, video_title: str, genre: str, emphasis: str):
    import workflow

    log = Log()
    out_base.mkdir(parents=True, exist_ok=True)
    path, _t = await workflow._generate_thumbnail_assets(
        config=config, output_base=out_base, project_root=ROOT, theme=video_title,
        script=SimpleNamespace(title=video_title, description=video_title), visual_identity=None,
        generated_metadata={"title": video_title, "thumbnail_title": title},
        skip_thumbnail_in_mock=False, callbacks=log, thumbnail_bg_override=bg,
        thumbnail_panel={"genre": genre, "emphasis": emphasis},
    )
    return Image.open(path).convert("RGB"), log.lines


def caption(fonts, img: Image.Image, text: list[str], width: int = 640) -> Image.Image:
    small = img.resize((width, width * 9 // 16), Image.Resampling.LANCZOS)
    h = 40 * len(text) + 12
    out = Image.new("RGB", (width, small.height + h), (24, 24, 24))
    out.paste(small, (0, 0))
    d = ImageDraw.Draw(out)
    for i, t in enumerate(text):
        d.text((10, small.height + 8 + 40 * i), t, font=fonts.get(22), fill=(240, 240, 240), anchor="lt")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--font-dir", type=Path, default=Path("/Users/tada/radio-fonts"))
    parser.add_argument("--dl", type=Path, default=Path("/tmp/arg030_fonts034/dl"))
    parser.add_argument("--stage", type=Path, default=Path("/tmp/arg030_fonts034/radio-v3"))
    parser.add_argument("--work", type=Path, default=Path("/tmp/arg030_fonts034/v3_work"))
    parser.add_argument("--bg-dir", type=Path, default=Path("/tmp/arg030_thumb033/bg_v2"))
    parser.add_argument("--it-bg", type=Path, default=Path("/tmp/arg030_thumb033/bg_v3/ai_c2.png"))
    parser.add_argument("--v2-dir", type=Path, default=ROOT / ".pm" / "samples" / "034" / "v2")
    args = parser.parse_args(argv)

    stage_fonts(args.font_dir, args.dl, args.stage, ["MPLUS1p-Black.ttf"])
    os.environ["ARG_FONT_DIR"] = str(args.stage)
    from core.models.config import load_config
    from services import render_fonts
    import thumbnail_font_samples as fs
    import thumbnail_style_samples as samples

    config = load_config(ROOT, overlay=OVERLAY)
    v = config.yaml.video_renderer
    ui = samples.Fonts(args.font_dir / "BIZUDPGothic-Bold.ttf")
    args.out.mkdir(parents=True, exist_ok=True)
    index = [
        f"ARG_FONT_DIR={args.stage}",
        f"overlay={OVERLAY}",
        f"thumbnail_style={v.thumbnail_style} thumbnail_title_font={v.thumbnail_title_font!r} "
        f"thumbnail_tag_style={v.thumbnail_tag_style!r}",
        "制作日は workflow が今日の日付を入れる (v2 の見本は回の日付)",
        "",
    ]

    cols = {"v2": [], "v3": []}
    for ep in fs.episodes():
        bg = args.it_bg if ep.key == "ai" else args.bg_dir / f"{ep.key}_c{V2_PICKS[ep.key]}.png"
        img, logs = asyncio.run(draw(config, args.work / ep.key, bg, ep.title, ep.video_title, ep.genre, ep.emphasis))
        img.save(args.out / f"v3_{ep.key}.png")
        cols["v3"].append((ep, img))
        cols["v2"].append((ep, Image.open(args.v2_dir / f"3_recommended_{ep.key}.png").convert("RGB")))
        index += [f"[{ep.key}] {ep.title!r} 背景={bg}", *[f"  {m}" for m in logs]]
    samples.hstack([
        samples.list_column(ui, "v2 推奨(見本の道具)", cols["v2"], with_titles=True),
        samples.list_column(ui, "v3 本番の経路(overlay あり)", cols["v3"], with_titles=True),
    ]).save(args.out / "compare_list.jpg", quality=90)

    # 字が無い時の戻り
    index += ["", "## 字が無い時の戻り"]
    mplus = args.stage / "MPLUS1p-Black.ttf"
    mplus_chars = render_fonts.read_font_chars(mplus)
    mochiy_chars = render_fonts.read_font_chars(args.stage / "MochiyPopOne-Regular.ttf")
    lacking = [c for c in fs.jis_kanji((2,)) if ord(c) not in mplus_chars and ord(c) in mochiy_chars]
    # 見て分かる字を優先 (無ければ欠けている先頭の字)
    word = next((c for c in "鰻饅綺麒麟蠣檸檬噛嘘揃叩呟撫" if c in lacking), lacking[0])
    index.append(f"M PLUS 1p Black に無い JIS 第 2 水準の字: {len(lacking)} 字 (例 {''.join(lacking[:20])})。"
                 f"「{word}」を使う (Mochiy には有る)")
    bg = args.bg_dir / f"humid_c{V2_PICKS['humid']}.png"
    tiles = []
    cases = [
        ("MPLUS1p-Black.ttf", "冬の手入れが大事", "M PLUS 1p Black・欠けの無い題 → M PLUS で描く"),
        ("MPLUS1p-Black.ttf", f"冬の{word}は大丈夫？",f"M PLUS 1p Black・「{word}」が無い → この題だけ BIZ"),
        ("MochiyPopOne-Regular.ttf", "𠮟られない加湿器", "Mochiy Pop One・「𠮟」も有る → Mochiy のまま"),
    ]
    for i, (font, title, desc) in enumerate(cases):
        v.thumbnail_title_font = font
        img, logs = asyncio.run(draw(config, args.work / f"fallback{i}", bg, title, title, "life", ""))
        img.save(args.out / f"fallback_{i + 1}.png")
        index += [f"[{i + 1}] {desc}: {title!r}", *[f"  {m}" for m in logs]]
        warn = [m for m in logs if m.startswith("[WARN]")]
        tiles.append(caption(ui, img, [desc, (warn[0][:44] + "…") if warn else "WARN なし"]))
    v.thumbnail_title_font = "MochiyPopOne-Regular.ttf"
    samples.hstack(tiles, bg=(0, 0, 0)).save(args.out / "fallback.jpg", quality=90)
    for i in range(len(cases)):
        (args.out / f"fallback_{i + 1}.png").unlink()

    (args.out / "index.txt").write_text("\n".join(index) + "\n", encoding="utf-8")
    print("\n".join(index))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
