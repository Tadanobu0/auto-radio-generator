"""前の回の台本から、音だけを組み直す (ブリーフ 030 の確かめ。アップロード・公開・映像はしない)

使い方 (Mac の ARG の直下で。VOICEVOX が動いていること):
    python scripts/audio_finish_rebuild.py \
        --verified-script /Users/tada/arg-render/output/20261204_075258/<verified_script>.json \
        --out /tmp/arg030_rebuild_new \
        --overlay config/mac_audio.overlay.yaml \
        [--reading-fixes <表.json>] [--bgm-volume 0.05] [--bgm assets/bgm/xxx.mp3]

    # 比べる元 (今の作り) も同じ形で作るなら overlay を付けない:
    python scripts/audio_finish_rebuild.py --verified-script ... --out /tmp/arg030_rebuild_old --no-overlay

出力 (--out の下): audio/combined_audio.wav・subtitles.ass・turn_gaps_report.json・
voice_chain_report.json・audio_mix_report.json、audio_track.wav、audio.m4a (mux と同じ AAC 192k)、
timings.json (段ごとの秒)。元の回のフォルダには何も書かない。
ジングルは今と同じく毎回ランダムに選ぶので、元の回と同じジングルにはならない。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.models import SegmentTimelineEntry, VideoTimeline  # noqa: E402
from core.models.config import load_config  # noqa: E402
from services.audio_finishing.loudness import find_ffmpeg  # noqa: E402
from services.audio_synthesis.voicevox_client import VoicevoxClient  # noqa: E402
from core.models.verified_script import VerifiedScript  # noqa: E402
from services.script_loading.radio_director_loader import (  # noqa: E402
    RadioDirectorScriptLoader,
    build_script_segments,
)
from services.video_rendering.audio_track_renderer import AudioTrackRenderer  # noqa: E402


def _timeline(result, config, bgm_path: Path, bgm_volume: float) -> VideoTimeline:
    vc = config.yaml.video_renderer
    pre = float(getattr(vc, "pre_jingle_pause_sec", 0.5))
    entries = []
    for t in result.segment_timings:
        jingle_start = t.end_sec + pre if t.jingle_path and t.jingle_duration else None
        entries.append(SegmentTimelineEntry(
            segment_id=t.segment_id, segment_type=t.segment_type, topic_title=t.topic_title,
            audio_start_sec=t.start_sec, audio_end_sec=t.end_sec, duration_sec=t.duration_sec,
            video_duration_sec=t.duration_sec, video_cut_time_sec=t.end_sec,
            background_image_path=Path("unused.png"),
            jingle_path=t.jingle_path if jingle_start is not None else None,
            jingle_start_sec=jingle_start,
            jingle_duration_sec=t.jingle_duration if jingle_start is not None else None,
        ))
    return VideoTimeline(
        segments=entries, total_duration_sec=result.total_duration_sec,
        main_audio_path=result.audio_path, bgm_path=bgm_path, bgm_volume=bgm_volume,
        fade_in_sec=vc.bgm_fade_in_sec, fade_out_sec=vc.bgm_fade_out_sec,
        subtitle_path=result.subtitle_path,
    )


async def _main(args) -> int:
    src = Path(args.verified_script).resolve()
    out = Path(args.out).resolve()
    if out == src.parent or src.parent in out.parents:
        print(f"--out は元の回のフォルダの外にする: {out}")
        return 2
    if out.exists() and any(out.iterdir()):
        print(f"--out が空でない: {out}")
        return 2
    out.mkdir(parents=True, exist_ok=True)

    overlay = None if args.no_overlay else args.overlay
    config = load_config(ROOT, overlay=overlay) if overlay else load_config(ROOT)
    config.yaml.dev.mock_mode = False
    if args.bgm_volume is not None:
        config.yaml.video_renderer.bgm_volume = args.bgm_volume
    if args.speed_scale is not None:
        config.yaml.audio_synthesizer.speed_scale = args.speed_scale

    vs = VerifiedScript.model_validate_json(src.read_text(encoding="utf-8"))
    script = RadioDirectorScriptLoader().load(src)
    segments = build_script_segments(vs)

    reading_fixes = None
    if args.reading_fixes:
        from services.audio_synthesis.reading_fixes import load_reading_fixes
        reading_fixes = load_reading_fixes(args.reading_fixes)

    timings: dict = {"overlay": overlay}
    t0 = time.time()
    client = VoicevoxClient(config, reading_fixes=reading_fixes)
    if not await client.check_engine_status():
        return 3
    result = await client.synthesize(script, out / "audio", segments=segments)
    timings["synthesize_and_voice_chain_sec"] = round(time.time() - t0, 1)

    bgm_path = Path(args.bgm) if args.bgm else ROOT / config.yaml.paths.bgm_file
    timeline = _timeline(result, config, bgm_path, config.yaml.video_renderer.bgm_volume)
    t1 = time.time()
    track = await AudioTrackRenderer(config).render_audio_track(timeline, out / "audio_track.wav")
    timings["mix_and_master_sec"] = round(time.time() - t1, 1)

    subprocess.run([find_ffmpeg(), "-y", "-hide_banner", "-i", str(track), "-c:a", "aac", "-b:a", "192k",
                    str(out / "audio.m4a")], check=True, capture_output=True)
    timings["total_sec"] = round(time.time() - t0, 1)
    timings["duration_sec"] = result.total_duration_sec
    (out / "timings.json").write_text(json.dumps(timings, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(timings, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verified-script", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--overlay", default="config/mac_audio.overlay.yaml")
    ap.add_argument("--no-overlay", action="store_true", help="今の作りで組む (比べる元)")
    ap.add_argument("--reading-fixes")
    ap.add_argument("--bgm")
    ap.add_argument("--bgm-volume", type=float, help="本番の UI の値 (ダッキングの倍率に使う)")
    ap.add_argument("--speed-scale", type=float)
    return asyncio.run(_main(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
