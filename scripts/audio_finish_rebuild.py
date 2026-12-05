"""前の回の台本から、音だけを組み直す (ブリーフ 030 の確かめ。アップロード・公開・映像はしない)

使い方 (Mac の ARG の直下で。VOICEVOX が動いていること):
    python scripts/audio_finish_rebuild.py \
        --verified-script /Users/tada/arg-render/output/20261204_075258/<verified_script>.json \
        --out /tmp/arg030_rebuild_new \
        --overlay config/mac_audio.overlay.yaml \
        [--reading-fixes <表.json>] [--bgm-volume 0.05] [--bgm assets/bgm/xxx.mp3]

    # 比べる元 (今の作り) も同じ形で作るなら overlay を付けない:
    python scripts/audio_finish_rebuild.py --verified-script ... --out /tmp/arg030_rebuild_old --no-overlay

    # verified_script が無く、VOICEVOX も使わないとき (030 の確かめはこの形): 回のフォルダの
    # script_artifact.json と、その回の声を字幕の発話の区間で切って VOICEVOX の返事の代わりに使う
    python scripts/audio_finish_rebuild.py \
        --verified-script <回>/script_artifact.json --out /tmp/arg030_new \
        --replay-voice <回>/audio/combined_audio.wav --replay-ass <回>/audio/subtitles.ass \
        --bgm-volume 0.05 --fade-sec 5 --bgm "<本番の BGM>" --jingles-dir ~/arg-render/assets/jingles

出力 (--out の下): audio/combined_audio.wav・subtitles.ass・turn_gaps_report.json・
voice_chain_report.json・audio_mix_report.json、audio_track.wav、audio.m4a (mux と同じ AAC 192k)、
timings.json (段ごとの秒)。元の回のフォルダには何も書かない。
ジングルは今と同じく毎回ランダムに選ぶので、元の回と同じジングルにはならない。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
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


def _cut_replay_clips(voice: Path, ass: Path, sample_rate: int) -> list[bytes]:
    """前の回の combined_audio.wav を、字幕の発話の区間 (冒頭 2 秒込みの時刻) で切った wav の並び。

    字幕の時刻は 1/100 秒に切り捨てなので、区間は発話の wav (前後の無音を含む) と最大 10 ms ずれる。
    """
    import io
    import wave

    sys.path.insert(0, str(ROOT / "scripts"))
    from audio_finish_measure import read_turns  # noqa: E402

    proc = subprocess.run(
        [find_ffmpeg(), "-v", "error", "-i", str(voice), "-ac", "1", "-ar", str(sample_rate),
         "-f", "s16le", "-"],
        capture_output=True, check=True,
    )
    pcm = proc.stdout
    clips = []
    for t in read_turns(ass):
        a = int(round(t["start"] * sample_rate)) * 2
        b = int(round(t["end"] * sample_rate)) * 2
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes(pcm[a:b])
        clips.append(buf.getvalue())
    return clips


class _ReplayClient(VoicevoxClient):
    def __init__(self, config, clips: list[bytes]):
        super().__init__(config)
        self._clips = list(clips)
        self._next = 0

    async def _synthesize_phrase(self, client, text, speaker_id, speed_scale) -> bytes:
        clip = self._clips[self._next]
        self._next += 1
        return clip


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

    if args.fade_sec is not None:
        config.yaml.video_renderer.bgm_fade_in_sec = args.fade_sec
        config.yaml.video_renderer.bgm_fade_out_sec = args.fade_sec

    if src.name == "script_artifact.json" or args.artifact:
        # 回のフォルダに残る RadioScriptArtifact (台本 + セグメント)。verified_script が無いときに使う
        from core.models.curation import ScriptSegment
        from core.models.script import RadioScriptArtifact

        artifact = RadioScriptArtifact.model_validate_json(src.read_text(encoding="utf-8"))
        script = artifact.script
        segments = [ScriptSegment.model_validate(s) for s in artifact.segments]
    else:
        vs = VerifiedScript.model_validate_json(src.read_text(encoding="utf-8"))
        script = RadioDirectorScriptLoader().load(src)
        segments = build_script_segments(vs)

    reading_fixes = None
    if args.reading_fixes:
        from services.audio_synthesis.reading_fixes import load_reading_fixes
        reading_fixes = load_reading_fixes(args.reading_fixes)

    timings: dict = {"overlay": overlay}
    t0 = time.time()
    if args.replay_voice:
        # VOICEVOX の代わりに、前の回の声を字幕の発話の区間で切って順に返す
        chain = config.yaml.audio_synthesizer.voice_chain
        sr = int(chain.sample_rate) if chain.enabled else 24000
        clips = _cut_replay_clips(Path(args.replay_voice), Path(args.replay_ass), sr)
        n_lines = len(script.get_dialogue_only())
        if len(clips) != n_lines:
            print(f"字幕の発話の数 {len(clips)} が台本 {n_lines} と合わない")
            return 4
        client = _ReplayClient(config, clips)
        timings["replay"] = {"voice": args.replay_voice, "sample_rate": sr, "phrases": len(clips)}
    else:
        client = VoicevoxClient(config, reading_fixes=reading_fixes)
    if args.jingles_dir:
        from services.media_processing import JingleProvider
        client.jingle_provider = JingleProvider(Path(args.jingles_dir))
    # 新旧で同じジングルを選ぶ (JingleProvider は random.choice)
    random.seed(args.seed)
    if not args.replay_voice and not await client.check_engine_status():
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
    ap.add_argument("--artifact", action="store_true", help="--verified-script に script_artifact.json を渡す")
    ap.add_argument("--jingles-dir", help="ジングルのフォルダ (既定は ARG の直下の assets/jingles)")
    ap.add_argument("--seed", type=int, default=1204, help="ジングルを選ぶ乱数の種 (新旧で同じにする)")
    ap.add_argument("--fade-sec", type=float, help="BGM のフェードイン / アウト (本番の UI の値)")
    ap.add_argument("--replay-voice", help="VOICEVOX の代わりに使う前の回の combined_audio.wav")
    ap.add_argument("--replay-ass", help="--replay-voice の回の subtitles.ass (発話の区間)")
    return asyncio.run(_main(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
