"""Single-image FFmpeg rendering path.

セグメント単位の動的背景を使わず、1 枚の背景画像で動画全体を合成する
モノリシック FFmpeg レンダリング経路。`segments` 引数なしで FFmpegRenderer
が呼び出された際に backward-compatible なフォールバックとして稼働する。
"""
import asyncio
from pathlib import Path

from rich.console import Console

from core.interfaces import ChapterMarker, RenderResult, SynthesisResult
from core.models import VideoTimeline

console = Console()


async def render_single_image(
    renderer,
    synthesis_result: SynthesisResult,
    background_image: Path,
    bgm_file: Path,
    output_path: Path,
    subtitle_path: Path,
    chapters: list[ChapterMarker],
) -> RenderResult:
    """Render a video using a single background image for the whole duration.

    モノリシック FFmpeg コマンドで 1 枚の背景画像と音声/BGM/字幕を合成する。
    `segments` が指定されていない呼び出し（後方互換パス）で使用される。
    """
    console.print("[cyan]動画を生成中（単一背景画像モード）...[/cyan]")
    
    # 設定値
    resolution = renderer.video_config.output_resolution
    fps = renderer.video_config.output_fps
    bgm_volume = renderer.video_config.bgm_volume
    fade_in = renderer.video_config.bgm_fade_in_sec
    fade_out = renderer.video_config.bgm_fade_out_sec
    total_duration = synthesis_result.total_duration_sec

    # 音の仕上げ (030: mix.mode が fixed_gain・master.enabled) は、場面ありの経路と同じ
    # AudioTrackRenderer で先に音を作り、それをそのまま載せる (032)。既定の amix は今までどおり
    premixed_path = None
    if uses_audio_finishing(renderer.video_config):
        premixed_path = await render_premixed_audio(
            renderer, synthesis_result, bgm_file, output_path,
            bgm_volume=bgm_volume, fade_in=fade_in, fade_out=fade_out,
            resolution=resolution, fps=fps, subtitle_path=subtitle_path,
        )

    try:
        return await _encode(
            renderer, synthesis_result, background_image, bgm_file, output_path, subtitle_path, chapters,
            resolution, fps, bgm_volume, fade_in, fade_out, total_duration, premixed_path,
        )
    finally:
        keep_temp = getattr(getattr(renderer.config.yaml, "dev", None), "keep_temp_files", False)
        if premixed_path is not None and premixed_path.exists() and not keep_temp:
            premixed_path.unlink()


def uses_audio_finishing(video_config) -> bool:
    """mix.mode が fixed_gain なら音の仕上げの経路 (master は fixed_gain のときだけ入にできる)。"""
    mix_cfg = getattr(video_config, "mix", None)
    return mix_cfg is not None and getattr(mix_cfg, "mode", "amix") == "fixed_gain"


async def render_premixed_audio(
    renderer,
    synthesis_result: SynthesisResult,
    bgm_file: Path,
    output_path: Path,
    *,
    bgm_volume: float,
    fade_in: float,
    fade_out: float,
    resolution: str,
    fps: int,
    subtitle_path: Path | None,
) -> Path:
    """場面の無いタイムライン (ジングル無し) で AudioTrackRenderer に音を作らせる。"""
    timeline = VideoTimeline(
        segments=[],
        total_duration_sec=synthesis_result.total_duration_sec,
        main_audio_path=Path(synthesis_result.audio_path),
        bgm_path=Path(bgm_file),
        bgm_volume=bgm_volume,
        fade_in_sec=fade_in,
        fade_out_sec=fade_out,
        resolution=resolution,
        fps=fps,
        subtitle_path=subtitle_path,
    )
    audio_path = Path(output_path).with_name(Path(output_path).stem + ".audio_track.wav")
    audio_path.parent.mkdir(parents=True, exist_ok=True)
    return await renderer.audio_track_renderer.render_audio_track(timeline=timeline, output_path=audio_path)


async def _encode(
    renderer,
    synthesis_result: SynthesisResult,
    background_image: Path,
    bgm_file: Path,
    output_path: Path,
    subtitle_path: Path,
    chapters: list[ChapterMarker],
    resolution: str,
    fps: int,
    bgm_volume: float,
    fade_in: float,
    fade_out: float,
    total_duration: float,
    premixed_path: Path | None,
) -> RenderResult:
    # FFmpegコマンドを構築
    cmd = renderer._build_ffmpeg_command(
        background_image=background_image,
        audio_file=premixed_path if premixed_path is not None else synthesis_result.audio_path,
        bgm_file=bgm_file,
        subtitle_file=subtitle_path,
        output_path=output_path,
        resolution=resolution,
        fps=fps,
        bgm_volume=bgm_volume,
        fade_in_sec=fade_in,
        fade_out_sec=fade_out,
        total_duration_sec=total_duration,
        chapters=chapters,
        premixed_audio=premixed_path is not None,
    )

    # 非同期でFFmpegを実行
    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )
    
    stdout, stderr = await process.communicate()
    
    if process.returncode != 0:
        error_msg = stderr.decode('utf-8', errors='replace')
        console.print(f"[red]✗ FFmpeg エラー:[/red]\n{error_msg[-1000:]}")
        raise RuntimeError(f"FFmpeg failed with code {process.returncode}")
    
    # 結果を返す
    file_size_mb = output_path.stat().st_size / (1024 * 1024)
    
    console.print(f"[green]OK 動画生成完了[/green] {output_path.name}")
    console.print(f"  → サイズ: {file_size_mb:.1f} MB, 長さ: {total_duration:.1f}秒")
    
    return RenderResult(
        video_path=output_path,
        duration_sec=total_duration,
        file_size_mb=file_size_mb,
        segment_bg_generation_time=0.0  # Legacy mode does not generate dynamic backgrounds
    )
