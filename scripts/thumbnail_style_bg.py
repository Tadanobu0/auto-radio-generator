"""サムネイルの新しい型の見本用に、型ごとの背景を作る (ブリーフ 033)。

画像段と同じ経路 (ComfyUIClient + config/b70*.overlay.yaml) で、回ごとに型の背景を N 枚作る。
前置きは画像段と同じ SEGMENT_PROMPT_PREFIX (人・手・顔・文字・ロゴなし)。
構図は 024 と同じく「被写体は右 3 分の 1、左は無地の面」だが、被写体を大きくし、
面の色と明るさを型で決める (健康 = 明るい暖色 / IT = 暗い寒色 + 機器の光 / くらし = 部屋と家電)。
本番の設定・プロンプトは変えない。

例 (Mac):
    /Users/tada/.venvs/arg-test/bin/python scripts/thumbnail_style_bg.py \\
        --overlay config/b70.overlay.yaml --out /tmp/arg030_thumb033/bg --count 3

出力: <out>/<回>_cK.png、<out>/<回>.png (= c1。thumbnail_style_samples.py の --bg-dir に渡す)、
      <out>/<回>_sheet.jpg、<out>/prompts.txt
"""
from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FRAME = (
    "a realistic photograph seen straight on from the front at eye level. "
    "In the right third of the frame: {objects}, large, sharp and clearly recognizable, filling the height of "
    "the right third. The left half of the frame is {surface}, completely flat and smooth, "
    "a wide empty area kept clear for a title. {light}, shot on Kodak Portra 400 film, highly detailed"
)

GENRE_LOOK = {
    "health": dict(
        surface="a plain bright warm white wall lit by soft morning sun",
        light="Bright, airy, warm sunlight with gentle orange and peach tones, high key",
    ),
    "it": dict(
        surface="a plain dark navy blue wall in deep shadow",
        light="Dark low-key scene lit only by a cool blue glow from the device and a faint cyan rim light, deep blacks",
    ),
    "life": dict(
        surface="a plain light sage green painted wall in a tidy living room",
        light="Soft even daylight, fresh calm green and natural wood tones",
    ),
}

EPISODE_OBJECTS = {
    "vitd": ("health", "a white ceramic plate with a grilled salmon fillet and a small clear glass supplement bottle on a kitchen counter by a sunny window"),
    "ai": ("it", "an open laptop with a glowing blank screen and a smartphone lying beside it on a dark desk"),
    "humid": ("life", "one white ultrasonic humidifier releasing a soft plume of mist on a light wooden shelf"),
    "phone": ("health", "one smartphone lying face down on a small wooden bedside table next to a small glowing table lamp"),
}


def build_prompt(prefix: str, genre: str, objects: str) -> str:
    look = GENRE_LOOK[genre]
    return prefix + FRAME.format(objects=objects, surface=look["surface"], light=look["light"])


async def run(args) -> int:
    from PIL import Image

    from core.models.config import load_config
    from services.media_processing.comfyui_client import ComfyUIClient
    from services.script_generation.image_prompt_generator import ImagePromptGenerator

    config = load_config(overlay=args.overlay)
    client = ComfyUIClient(config)
    print(f"ComfyUI: {client.base_url} {client.width}x{client.height} steps={client.steps}")
    prefix = ImagePromptGenerator.SEGMENT_PROMPT_PREFIX
    args.out.mkdir(parents=True, exist_ok=True)
    log = []
    keys = args.only or list(EPISODE_OBJECTS)
    for key in keys:
        genre, objects = EPISODE_OBJECTS[key]
        prompt = build_prompt(prefix, genre, objects)
        log += [f"[{key}] genre={genre}", prompt, ""]
        paths = []
        for k in range(1, args.count + 1):
            path = args.out / f"{key}_c{k}.png"
            await client.generate_image(prompt, path, context_type="thumbnail", seed=args.seed + k)
            paths.append(path)
            print(f"wrote {path}")
        shutil.copyfile(paths[0], args.out / f"{key}.png")
        # 一覧 (横に並べるだけ。番号は左から c1, c2, ...)
        images = [Image.open(p).convert("RGB").resize((640, 360)) for p in paths]
        sheet = Image.new("RGB", (650 * len(images) - 10, 360), (0, 0, 0))
        for i, img in enumerate(images):
            sheet.paste(img, (i * 650, 0))
        sheet.save(args.out / f"{key}_sheet.jpg", quality=88)
    (args.out / "prompts.txt").write_text("\n".join(log), encoding="utf-8")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overlay", default="config/b70.overlay.yaml")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--seed", type=int, default=33000)
    parser.add_argument("--only", nargs="*", default=None)
    args = parser.parse_args(argv)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
