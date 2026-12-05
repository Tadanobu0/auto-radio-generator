"""Audio track renderer for Phase B of 3-phase pipeline

Renders complete audio track with:
- Main audio (VOICEVOX synthesis)
- BGM (with fade in/out and volume control)
- Jingles (inserted at segment boundaries)
- Loudness normalization (YouTube standard: -14 LUFS)
"""
import asyncio
import logging
import shutil
from pathlib import Path

from rich.console import Console

from core.models import AppConfig, VideoTimeline

logger = logging.getLogger(__name__)
console = Console()


class AudioTrackRenderer:
    """Audio track renderer
    
    Generates a complete mixed audio track from timeline information.
    This is Phase B (Audio) of the 3-phase rendering pipeline.
    """
    
    def __init__(self, config: AppConfig):
        """Initialize audio track renderer
        
        Args:
            config: Application configuration
        """
        self.config = config
        self.ffmpeg_path = self._find_ffmpeg()
        
        # Cache video config settings for BGM ducking
        video_config = getattr(config.yaml, "video_renderer", None)
        self.enable_ducking = getattr(video_config, "enable_bgm_ducking", False) if video_config else False
        self.ducking_level = getattr(video_config, "bgm_ducking_level", 0.04) if video_config else 0.04
    
    def _find_ffmpeg(self) -> str:
        """Find FFmpeg executable path"""
        # Check project root
        project_ffmpeg = self.config.project_root.parent / "ffmpeg.exe"
        if project_ffmpeg.exists():
            return str(project_ffmpeg)
        
        # Check PATH
        ffmpeg_in_path = shutil.which("ffmpeg")
        if ffmpeg_in_path:
            return ffmpeg_in_path
        
        return "ffmpeg"
    
    async def render_audio_track(
        self,
        timeline: VideoTimeline,
        output_path: Path,
    ) -> Path:
        """Render complete audio track
        
        Args:
            timeline: Video timeline with all segment and audio information
            output_path: Output audio file path (e.g., temp_audio_track.wav)
        
        Returns:
            Path: Generated audio track path
        """
        console.print("[cyan]Rendering audio track...[/cyan]")

        # 固定利得のミックス (030)。mix.mode が既定の "amix" なら今までどおり下へ
        video_config = getattr(self.config.yaml, "video_renderer", None)
        mix_cfg = getattr(video_config, "mix", None)
        if mix_cfg is not None and getattr(mix_cfg, "mode", "amix") == "fixed_gain":
            return await self._render_fixed_gain(timeline, output_path, mix_cfg, getattr(video_config, "master", None))

        # Build FFmpeg command
        cmd = self._build_ffmpeg_command(timeline, output_path)
        
        # Debug output
        console.print(f"[dim]Audio track inputs: main + BGM + {self._count_jingles(timeline)} jingles[/dim]")
        
        # Execute FFmpeg
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        
        stdout, stderr = await process.communicate()
        
        if process.returncode != 0:
            error_msg = stderr.decode('utf-8', errors='replace')
            logger.error(f"Audio track rendering failed: {error_msg}")
            logger.error(f"FFmpeg command: {' '.join(cmd)}")
            console.print(f"[red]✗ Audio track rendering failed[/red]")
            console.print(f"[red]FFmpeg error output:[/red]")
            console.print(f"[dim]{error_msg}[/dim]")
            raise RuntimeError(f"FFmpeg audio rendering failed with code {process.returncode}\n\nFFmpeg error:\n{error_msg}")
        
        console.print(f"[green]✓ Audio track rendered: {output_path.name}[/green]")
        return output_path
    
    def _build_ffmpeg_command(self, timeline: VideoTimeline, output_path: Path) -> list[str]:
        """Build FFmpeg command for audio track rendering
        
        Args:
            timeline: Video timeline
            output_path: Output file path
        
        Returns:
            list[str]: FFmpeg command arguments
        """
        # Input files
        # [0] = Main audio (VOICEVOX)
        # [1] = BGM
        # [2..N] = Jingles (if any)
        
        input_args = [
            "-i", str(timeline.main_audio_path),
            "-stream_loop", "-1", "-i", str(timeline.bgm_path),
        ]
        
        # Collect jingles
        jingle_segments = [seg for seg in timeline.segments if seg.jingle_path]
        for seg in jingle_segments:
            input_args.extend(["-i", str(seg.jingle_path)])
        
        # Build filter_complex
        filter_parts = []
        
        # 1. BGM processing: volume + fade in/out
        bgm_filter = self._build_bgm_filter(timeline)
        filter_parts.append(bgm_filter)
        
        # 2. Jingle processing: delay to correct timing
        if jingle_segments:
            jingle_filters = self._build_jingle_filters(jingle_segments)
            filter_parts.extend(jingle_filters)
        
        # 3. Mix all audio streams
        mix_filter = self._build_mix_filter(len(jingle_segments))
        filter_parts.append(mix_filter)
        
        # 4. Loudness normalization (YouTube standard)
        normalize_filter = "[mixed]loudnorm=I=-14:TP=-1:LRA=11[aout]"
        filter_parts.append(normalize_filter)
        
        filter_complex = ";".join(filter_parts)
        
        cmd = [
            self.ffmpeg_path,
            "-y",  # Overwrite output
            *input_args,
            "-filter_complex", filter_complex,
            "-map", "[aout]",
            "-c:a", "pcm_s16le",  # Uncompressed WAV (avoid re-encoding in muxing phase)
            "-ar", "48000",       # 48kHz sample rate
            "-ac", "2",           # Stereo
            str(output_path)
        ]
        
        return cmd
    
    def _build_bgm_filter(self, timeline: VideoTimeline) -> str:
        """Build BGM filter with volume, fade in/out, and ducking during jingles
        
        Args:
            timeline: Video timeline
        
        Returns:
            str: BGM filter string
        """
        fade_out_start = max(0, timeline.total_duration_sec - timeline.fade_out_sec)
        normal_level = timeline.bgm_volume
        
        # Collect jingle periods for ducking
        jingle_periods = []
        if self.enable_ducking:
            for seg in timeline.segments:
                if seg.jingle_start_sec is not None and seg.jingle_duration_sec is not None:
                    start = seg.jingle_start_sec
                    end = start + seg.jingle_duration_sec
                    jingle_periods.append((start, end))
        
        # Build filter with or without ducking
        if jingle_periods:
            # Guard against invalid volume settings (prevent division by zero)
            if normal_level <= 0:
                logger.error(
                    f"Invalid BGM volume: {normal_level} (must be > 0). Using safe default 0.15"
                )
                normal_level = 0.15  # Safe fallback
            
            if self.ducking_level < 0:
                logger.warning(
                    f"Invalid ducking level: {self.ducking_level} (must be >= 0). Using default 0.04"
                )
                ducking_level = 0.04
            else:
                ducking_level = self.ducking_level
            
            # Validate ducking level to prevent volume increase
            if ducking_level >= normal_level:
                logger.warning(
                    f"Ducking level ({ducking_level}) >= normal level ({normal_level}), "
                    f"clamping to {normal_level * 0.25:.4f}"
                )
                ducking_level = normal_level * 0.25
            
            # Calculate ducking multiplier (ratio to apply during jingle periods)
            # At this point, normal_level > 0 is guaranteed by the guard above
            ducking_multiplier = ducking_level / normal_level
            
            # Build between conditions using + for OR (FFmpeg expression syntax)
            between_conditions = "+".join(
                f"between(t,{start},{end})" for start, end in jingle_periods
            )
            
            # Two-stage volume control:
            # 1. Set base volume to normal level
            # 2. Apply ducking multiplier during jingle periods
            return (
                f"[1:a]volume={normal_level},"
                f"volume={ducking_multiplier}:enable='{between_conditions}',"
                f"afade=t=in:st=0:d={timeline.fade_in_sec},"
                f"afade=t=out:st={fade_out_start}:d={timeline.fade_out_sec}[bgm]"
            )
        else:
            # No ducking (original behavior)
            return (
                f"[1:a]volume={timeline.bgm_volume},"
                f"afade=t=in:st=0:d={timeline.fade_in_sec},"
                f"afade=t=out:st={fade_out_start}:d={timeline.fade_out_sec}[bgm]"
            )
    
    def _build_jingle_filters(self, jingle_segments: list) -> list[str]:
        """Build jingle filters with delay for correct timing
        
        Args:
            jingle_segments: Segments with jingles
        
        Returns:
            list[str]: List of jingle filter strings
        """
        filters = []
        
        for i, seg in enumerate(jingle_segments):
            if seg.jingle_start_sec is None:
                continue
            
            # Calculate delay in milliseconds
            delay_ms = int(seg.jingle_start_sec * 1000)
            
            # Input index: 0=main, 1=bgm, 2+=jingles
            input_idx = i + 2
            
            # Apply delay to position jingle at correct time
            filters.append(f"[{input_idx}:a]adelay=delays={delay_ms}|{delay_ms}[jingle{i}]")
        
        return filters
    
    def _build_mix_filter(self, jingle_count: int) -> str:
        """Build audio mixing filter
        
        Args:
            jingle_count: Number of jingles
        
        Returns:
            str: Mix filter string
        """
        # Combine: main audio + BGM + all jingles
        inputs = ["[0:a]", "[bgm]"]
        inputs.extend([f"[jingle{i}]" for i in range(jingle_count)])
        
        input_str = "".join(inputs)
        n = len(inputs)
        
        # amix: mix multiple audio streams
        # duration=first: use duration of first input (main audio)
        # dropout_transition: smooth transition when streams end
        return f"{input_str}amix=inputs={n}:duration=first:dropout_transition=2[mixed]"
    
    # ------------------------------------------------------------------
    # 固定利得のミックス (ブリーフ 030)
    # ------------------------------------------------------------------
    def _jingle_periods(self, timeline: VideoTimeline) -> list[tuple[float, float]]:
        periods = []
        if self.enable_ducking:
            for seg in timeline.segments:
                if seg.jingle_start_sec is not None and seg.jingle_duration_sec is not None:
                    periods.append((seg.jingle_start_sec, seg.jingle_start_sec + seg.jingle_duration_sec))
        return periods

    def _plan_fixed_gains(self, timeline: VideoTimeline, mix_cfg):
        """声・BGM・ジングルのファイルを測って利得を決める (ffmpeg の ebur128)。"""
        import math

        from services.audio_finishing.fixed_mix import plan_gains
        from services.audio_finishing.loudness import measure_file

        voice = measure_file(timeline.main_audio_path, ffmpeg=self.ffmpeg_path, true_peak=False)
        bgm = measure_file(timeline.bgm_path, ffmpeg=self.ffmpeg_path, true_peak=False)
        cache: dict[str, float] = {}
        jingle_lufs = []
        for seg in timeline.segments:
            if not seg.jingle_path or seg.jingle_start_sec is None:
                continue
            key = str(seg.jingle_path)
            if key not in cache:
                cache[key] = measure_file(seg.jingle_path, ffmpeg=self.ffmpeg_path, true_peak=False).integrated_lufs
            jingle_lufs.append(cache[key])
        for name, value in [("声", voice.integrated_lufs), ("BGM", bgm.integrated_lufs)] + [
            (f"ジングル{i}", v) for i, v in enumerate(jingle_lufs)
        ]:
            if not math.isfinite(value):
                raise RuntimeError(f"固定利得のミックス: {name} の大きさを測れない ({value})")
        return plan_gains(voice.integrated_lufs, bgm.integrated_lufs, jingle_lufs, mix_cfg)

    def _build_fixed_gain_command(
        self,
        timeline: VideoTimeline,
        output_path: Path,
        gains,
        finish: str,
    ) -> list[str]:
        """固定利得のミックスの ffmpeg コマンド。finish="none" なら f32le の生データ (48k / 2ch) を書く。"""
        from services.audio_finishing.fixed_mix import build_fixed_mix_filter, ducking_multiplier

        jingle_segments = [
            seg for seg in timeline.segments if seg.jingle_path and seg.jingle_start_sec is not None
        ]
        input_args = [
            "-i", str(timeline.main_audio_path),
            "-stream_loop", "-1", "-i", str(timeline.bgm_path),
        ]
        for seg in jingle_segments:
            input_args.extend(["-i", str(seg.jingle_path)])
        periods = self._jingle_periods(timeline)
        filter_complex = build_fixed_mix_filter(
            gains,
            [int(seg.jingle_start_sec * 1000) for seg in jingle_segments],
            timeline.total_duration_sec,
            timeline.fade_in_sec,
            timeline.fade_out_sec,
            jingle_periods=periods,
            duck_multiplier=ducking_multiplier(timeline.bgm_volume, self.ducking_level) if periods else None,
            finish=finish,
        )
        if finish == "none":
            out_args = ["-c:a", "pcm_f32le", "-f", "f32le", "-ar", "48000", "-ac", "2", str(output_path)]
        else:
            out_args = ["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(output_path)]
        return [self.ffmpeg_path, "-y", *input_args, "-filter_complex", filter_complex, "-map", "[aout]", *out_args]

    async def _run_ffmpeg(self, cmd: list[str]) -> None:
        process = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await process.communicate()
        if process.returncode != 0:
            error_msg = stderr.decode("utf-8", errors="replace")
            logger.error(f"Audio track rendering failed: {error_msg}")
            logger.error(f"FFmpeg command: {' '.join(cmd)}")
            raise RuntimeError(f"FFmpeg audio rendering failed with code {process.returncode}\n\nFFmpeg error:\n{error_msg}")

    async def _render_fixed_gain(self, timeline: VideoTimeline, output_path: Path, mix_cfg, master_cfg) -> Path:
        import json
        import time

        from services.audio_finishing.mastering import master_mix

        started = time.time()
        # 測るのと Ozone は重いので別スレッドで (映像トラックの ffmpeg と並んで走るため)
        gains = await asyncio.to_thread(self._plan_fixed_gains, timeline, mix_cfg)
        use_master = bool(master_cfg is not None and getattr(master_cfg, "enabled", False))
        console.print(
            f"[dim]固定利得のミックス: 声 {gains.voice_lufs:.2f} LUFS / BGM {gains.bgm_gain_db:+.2f} dB / "
            f"ジングル {', '.join(f'{g:+.2f}' for g in gains.jingle_gain_db) or 'なし'} dB / "
            f"仕上げ {'Ozone' if use_master else 'loudnorm'}[/dim]"
        )
        report: dict = {
            "mode": "fixed_gain",
            "voice_lufs": round(gains.voice_lufs, 2),
            "bgm_lufs": round(gains.bgm_lufs, 2),
            "bgm_gain_db": round(gains.bgm_gain_db, 2),
            "jingle_lufs": [round(v, 2) for v in gains.jingle_lufs],
            "jingle_gain_db": [round(v, 2) for v in gains.jingle_gain_db],
            "finish": "ozone" if use_master else "loudnorm",
        }

        if use_master:
            raw = Path(output_path).with_suffix(".premaster.f32")
            try:
                await self._run_ffmpeg(self._build_fixed_gain_command(timeline, raw, gains, finish="none"))
                # iZotope の VST3 はメインスレッドでしか読み込めない (別スレッドだと pedalboard が
                # "must be reloaded on the main thread" で止まる)。ここだけはイベントループの上で回す
                # (その間、並んで走る映像トラックの ffmpeg の出力の読み取りが止まり、映像は少し待つ)
                report["master"] = master_mix(
                    raw, 48000, 2, Path(output_path), master_cfg, self.ffmpeg_path, Path(output_path).parent
                )
            finally:
                if raw.exists():
                    raw.unlink()
        else:
            await self._run_ffmpeg(self._build_fixed_gain_command(timeline, Path(output_path), gains, finish="loudnorm"))

        report["seconds"] = round(time.time() - started, 1)
        try:
            report_path = Path(timeline.main_audio_path).parent / "audio_mix_report.json"
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            console.print(f"[dim]ミックスの記録: {report_path}[/dim]")
        except Exception as e:  # 記録が書けなくても音はできている
            logger.warning(f"audio_mix_report.json を書けない: {e}")
        console.print(f"[green]✓ Audio track rendered (fixed gain): {Path(output_path).name}[/green]")
        return Path(output_path)

    def _count_jingles(self, timeline: VideoTimeline) -> int:
        """Count number of jingles in timeline
        
        Args:
            timeline: Video timeline
        
        Returns:
            int: Number of jingles
        """
        return sum(1 for seg in timeline.segments if seg.jingle_path)
