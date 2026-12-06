"""033 の 4 回分を本番の経路 (genre_panel) で描き直し、v2 と並べる (ブリーフ 033、PM 12/6 17:25)。

- サムネイルは services/media_processing/genre_thumbnail.GenreThumbnailGenerator (本番と同じ) で描く
- 背景は v2 と同じ (--v2-bg-dir の <回>_cK.png)。IT の回だけ、画面を暗いガラスにする指示を足した本番の
  プロンプト (ImagePromptGenerator._compose_thumbnail_panel_prompt) と ThumbnailBackgroundGenerator
  (panel_genre="it"、縦長 832x1024) で作り直す (--regen-it)
- 出力 (<out>/):
    C3_<回>.png         本番の経路で描いた原寸
    compare_list.jpg    幅 320px で「v2 / v3」を並べた一覧 (動画の題・尺の目安つき)
    zoom_kanji.jpg      「寝」など画数の多い字の拡大 (v2 / v3)。太らせる縁を 1/40 → 1/90 にした効き目
    zoom_it_screen.jpg  IT の回の右の面 (v2 / v3)。画面を暗くした効き目
    index.txt

例 (Mac):
    /Users/tada/.venvs/arg-test/bin/python scripts/thumbnail_panel_v3.py --out .pm/samples/033/v3 \\
        --v2-bg-dir /tmp/arg030_thumb033/bg_v2 --regen-it --it-bg-dir /tmp/arg030_thumb033/bg_v3
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

V2_PICKS = {"vitd": 3, "ai": 3, "humid": 2, "phone": 1}
IT_PLACE = "a quiet home office at night"
IT_OBJECTS = "an open laptop on a dark wooden desk"


async def regen_it_background(out_dir: Path, overlays: str, count: int, seed: int) -> tuple[list[Path], str]:
    from core.models.config import load_config
    from services.media_processing.thumbnail_background_generator import ThumbnailBackgroundGenerator

    config = load_config(overlay=overlays)
    gen = ThumbnailBackgroundGenerator(config, output_dir=out_dir, panel_genre="it")
    prompt = gen.prompt_generator._compose_thumbnail_panel_prompt(IT_PLACE, IT_OBJECTS, "it")
    print(f"IT background: {gen.image_client.base_url} {gen.image_client.width}x{gen.image_client.height}")
    paths = []
    for k in range(1, count + 1):
        path = await gen.generate(theme="AI", script_summary="", output_path=out_dir / f"ai_c{k}.png",
                                  prompt=prompt, seed=seed + k)
        paths.append(Path(path))
    return paths, prompt


def zoom(images: list[tuple[str, Image.Image]], box, scale: int, fonts) -> Image.Image:
    crops = [(name, img.crop(box).resize(((box[2] - box[0]) * scale, (box[3] - box[1]) * scale),
                                          Image.Resampling.LANCZOS)) for name, img in images]
    w = sum(c.width for _, c in crops) + 12 * (len(crops) - 1)
    h = crops[0][1].height + 48
    sheet = Image.new("RGB", (w, h), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    x = 0
    for name, c in crops:
        d.text((x + 10, 24), name, font=fonts.get(28), fill=(240, 240, 240), anchor="lm")
        sheet.paste(c, (x, 48))
        x += c.width + 12
    return sheet


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--v2-dir", type=Path, default=ROOT / ".pm" / "samples" / "033" / "v2")
    parser.add_argument("--v2-bg-dir", type=Path, required=True)
    parser.add_argument("--font-dir", type=Path, default=Path("/Users/tada/radio-fonts"))
    parser.add_argument("--regen-it", action="store_true")
    parser.add_argument("--it-bg-dir", type=Path, default=Path("/tmp/arg030_thumb033/bg_v3"))
    parser.add_argument("--it-pick", type=int, default=1)
    parser.add_argument("--overlay", default="config/b70.overlay.yaml,config/thumbnail_panel.overlay.yaml")
    args = parser.parse_args(argv)

    # 本番の Mac の書き出しと同じ字体 (render_fonts は ARG_FONT_DIR を読む)
    os.environ["ARG_FONT_DIR"] = str(args.font_dir)
    from services.media_processing import genre_thumbnail as gt
    import thumbnail_style_samples as samples

    fonts = samples.Fonts(samples.find_font(args.font_dir))
    args.out.mkdir(parents=True, exist_ok=True)
    index = [f"font: {gt.panel_font_path()}", f"太らせる縁: size // 90 (v2 は size // 40)", ""]

    it_bg = None
    if not args.regen_it and (args.it_bg_dir / f"ai_c{args.it_pick}.png").is_file():
        it_bg = args.it_bg_dir / f"ai_c{args.it_pick}.png"  # 前に作り直した IT の背景を使う
        index += [f"IT の背景: {it_bg} (前に作り直した候補 c{args.it_pick})", ""]
        cands = sorted(args.it_bg_dir.glob("ai_c*.png"))
        samples_sheet = [Image.open(p).convert("RGB").resize((292, 360)) for p in cands]
        if samples_sheet:
            import thumbnail_style_samples as _s

            _s.hstack(samples_sheet, bg=(0, 0, 0)).save(args.out / "it_background_candidates.jpg", quality=88)
    if args.regen_it:
        args.it_bg_dir.mkdir(parents=True, exist_ok=True)
        paths, prompt = asyncio.run(regen_it_background(args.it_bg_dir, args.overlay, 3, 33300))
        it_bg = paths[args.it_pick - 1]
        sheet = samples.hstack([Image.open(p).convert("RGB").resize((292, 360)) for p in paths], bg=(0, 0, 0))
        sheet.save(args.out / "it_background_candidates.jpg", quality=88)
        index += ["IT の背景のプロンプト (本番の _compose_thumbnail_panel_prompt):", prompt,
                  f"候補: {[str(p) for p in paths]} → c{args.it_pick} を使った", ""]

    cols = {"v2": [], "v3": []}
    pairs = {}
    gen = gt.GenreThumbnailGenerator()
    for ep in samples.EPISODES:
        bg = args.v2_bg_dir / f"{ep.key}_c{V2_PICKS[ep.key]}.png"
        if ep.key == "ai" and it_bg is not None:
            bg = it_bg
        out = args.out / f"C3_{ep.key}.png"
        gen.generate(title=ep.video_title, background_path=bg, output_path=out, thumbnail_title=ep.title,
                     genre=ep.genre, emphasis=ep.emphasis, date=ep.date)
        info = gen.last_info
        v3 = Image.open(out).convert("RGB")
        v2 = Image.open(args.v2_dir / f"C2_{ep.key}.png").convert("RGB")
        cols["v2"].append((ep, v2))
        cols["v3"].append((ep, v3))
        pairs[ep.key] = (v2, v3)
        index.append(f"[{ep.key}] {ep.title!r} genre={info['genre']} emphasis={info['emphasis']!r} "
                     f"{info['size']}px (幅 320px で {info['size'] / 4:.1f}px) 行={info['lines']} 背景={bg}")

    samples.hstack([
        samples.list_column(fonts, "v2(前回の見本)", cols["v2"], with_titles=True),
        samples.list_column(fonts, "v3(本番の経路)", cols["v3"], with_titles=True),
    ]).save(args.out / "compare_list.jpg", quality=90)

    # 画数の多い字の拡大: スマホの回の 1 行目「寝る前の」と、加湿器の回の 1 行目「加湿器の」
    v2p, v3p = pairs["phone"]
    v2h, v3h = pairs["humid"]
    kanji = samples.hstack([
        zoom([("v2 寝る前の", v2p), ("v3 寝る前の", v3p)], (30, 130, 400, 345), 2, fonts),
        zoom([("v2 加湿器の", v2h), ("v3 加湿器の", v3h)], (30, 130, 400, 345), 2, fonts),
    ], bg=(0, 0, 0))
    kanji.save(args.out / "zoom_kanji.jpg", quality=92)
    v2a, v3a = pairs["ai"]
    zoom([("v2 IT の右の面", v2a), ("v3 IT の右の面", v3a)], (733, 0, 1280, 720), 1, fonts).save(
        args.out / "zoom_it_screen.jpg", quality=90)

    (args.out / "index.txt").write_text("\n".join(index) + "\n", encoding="utf-8")
    print("\n".join(index))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
