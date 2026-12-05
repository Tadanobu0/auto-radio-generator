"""ブリーフ 032: Mac の書き出し用の overlay (config/mac_render.overlay.yaml) と 1 枚画像の経路。

- overlay を重ねると video_renderer.use_gpu が false になる (config.yaml の既定 true は変えない)
- 1 枚画像の経路 (_render_single_image) が overlay の下で libx264 のコマンドを組む
- 1 枚画像の経路でも、音の仕上げ (mix.mode: fixed_gain) が入なら AudioTrackRenderer を通す。
  既定の amix のときは今までどおり
ffmpeg は起動しない (create_subprocess_exec を差し替えてコマンドだけ取る)。
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from core.interfaces import SynthesisResult
from core.models.config import AppConfig, YamlConfig, deep_merge, load_config
from services.video_rendering import ffmpeg_renderer_single_image as single_image
from services.video_rendering.ffmpeg_renderer import FfmpegRenderer

ROOT = Path(__file__).resolve().parent.parent
MAC_RENDER = "config/mac_render.overlay.yaml"
MAC_AUDIO = "config/mac_audio.overlay.yaml"


def _yaml(*overlays: str) -> YamlConfig:
    data = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    for name in overlays:
        data = deep_merge(data, yaml.safe_load((ROOT / name).read_text(encoding="utf-8")))
    return YamlConfig.model_validate(data)


# ---------------------------------------------------------------------------
# overlay
# ---------------------------------------------------------------------------
def test_overlay_file_only_sets_use_gpu_false():
    data = yaml.safe_load((ROOT / MAC_RENDER).read_text(encoding="utf-8"))
    assert data == {"video_renderer": {"use_gpu": False}}


def test_overlay_turns_use_gpu_off(monkeypatch):
    monkeypatch.delenv("ARG_CONFIG", raising=False)
    # 既定 (Windows の値) は変えない
    assert load_config(ROOT).yaml.video_renderer.use_gpu is True
    cfg = load_config(ROOT, overlay=MAC_RENDER)
    assert cfg.yaml.video_renderer.use_gpu is False
    # 他の値は config.yaml のまま
    plain = load_config(ROOT).yaml.model_dump()
    plain["video_renderer"]["use_gpu"] = False
    assert cfg.yaml.model_dump() == plain


def test_overlay_stacks_first_with_mac_audio(monkeypatch):
    monkeypatch.delenv("ARG_CONFIG", raising=False)
    cfg = load_config(ROOT, overlay=f"{MAC_RENDER},{MAC_AUDIO}")
    v = cfg.yaml.video_renderer
    assert v.use_gpu is False
    assert v.mix.mode == "fixed_gain" and v.master.enabled
    assert cfg.yaml.audio_synthesizer.voice_chain.enabled


# ---------------------------------------------------------------------------
# 1 枚画像の経路のコマンド
# ---------------------------------------------------------------------------
class _FakeProcess:
    returncode = 0

    async def communicate(self):
        return b"", b""


@pytest.fixture
def captured(monkeypatch):
    """ffmpeg の代わりに出力のファイルだけ作り、コマンドを取っておく。"""
    cmds: list[list[str]] = []

    async def fake_exec(*cmd, **kwargs):
        cmds.append(list(cmd))
        Path(cmd[-1]).write_bytes(b"\0" * 1024)
        return _FakeProcess()

    monkeypatch.setattr(single_image.asyncio, "create_subprocess_exec", fake_exec)
    return cmds


def _renderer(mock_app_config, yaml_config: YamlConfig) -> FfmpegRenderer:
    config = AppConfig(env=mock_app_config.env, yaml=yaml_config, project_root=mock_app_config.project_root)
    return FfmpegRenderer(config)


def _render(renderer: FfmpegRenderer, tmp_path: Path):
    import asyncio

    synthesis = SynthesisResult(
        audio_path=tmp_path / "voice.wav", subtitle_path=tmp_path / "none.ass", total_duration_sec=60.0,
    )
    return asyncio.run(renderer._render_single_image(
        synthesis_result=synthesis,
        background_image=tmp_path / "bg.png",
        bgm_file=tmp_path / "bgm.mp3",
        output_path=tmp_path / "out" / "video.mp4",
        subtitle_path=tmp_path / "none.ass",
        chapters=[],
    ))


def _out_dir(tmp_path: Path) -> Path:
    (tmp_path / "out").mkdir(exist_ok=True)
    return tmp_path


def test_single_image_uses_libx264_with_mac_render_overlay(mock_app_config, tmp_path, captured):
    _render(_renderer(mock_app_config, _yaml(MAC_RENDER)), _out_dir(tmp_path))
    (cmd,) = captured
    assert cmd[cmd.index("-c:v") + 1] == "libx264"
    assert cmd[cmd.index("-preset") + 1] == "medium"
    assert cmd[cmd.index("-crf") + 1] == "23"
    assert "h264_nvenc" not in cmd and "-cq" not in cmd


def test_single_image_default_config_still_nvenc(mock_app_config, tmp_path, captured):
    # overlay を重ねない config.yaml の既定 (Windows) は今までどおり NVENC
    _render(_renderer(mock_app_config, _yaml()), _out_dir(tmp_path))
    (cmd,) = captured
    assert cmd[cmd.index("-c:v") + 1] == "h264_nvenc"


def test_single_image_amix_path_unchanged(mock_app_config, tmp_path, captured, monkeypatch):
    renderer = _renderer(mock_app_config, _yaml(MAC_RENDER))

    async def must_not_run(**kwargs):
        raise AssertionError("amix の経路で AudioTrackRenderer を呼んだ")

    monkeypatch.setattr(renderer.audio_track_renderer, "render_audio_track", must_not_run)
    _render(renderer, _out_dir(tmp_path))
    (cmd,) = captured
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "[1:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[mixed]" in fc
    assert "[mixed]loudnorm=I=-14:TP=-1:LRA=11[aout]" in fc
    assert cmd[cmd.index("-i") + 3] == str(tmp_path / "voice.wav")
    assert str(tmp_path / "bgm.mp3") in cmd
    assert cmd[cmd.index("-map", cmd.index("-map") + 1) + 1] == "[aout]"


def test_single_image_fixed_gain_goes_through_audio_track_renderer(mock_app_config, tmp_path, captured, monkeypatch):
    renderer = _renderer(mock_app_config, _yaml(MAC_RENDER, MAC_AUDIO))
    seen = {}

    async def fake_audio_track(timeline, output_path):
        seen["timeline"] = timeline
        Path(output_path).write_bytes(b"RIFF")
        return Path(output_path)

    monkeypatch.setattr(renderer.audio_track_renderer, "render_audio_track", fake_audio_track)
    result = _render(renderer, _out_dir(tmp_path))

    tl = seen["timeline"]
    assert tl.segments == [] and tl.total_duration_sec == 60.0
    assert tl.main_audio_path == tmp_path / "voice.wav" and tl.bgm_path == tmp_path / "bgm.mp3"
    assert (tl.bgm_volume, tl.fade_in_sec, tl.fade_out_sec) == (0.15, 3.0, 3.0)

    (cmd,) = captured
    premixed = tmp_path / "out" / "video.audio_track.wav"
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "amix" not in fc and "loudnorm" not in fc and "[bgm]" not in fc
    assert cmd.count("-i") == 2 and str(premixed) in cmd and str(tmp_path / "bgm.mp3") not in cmd
    assert cmd[cmd.index("-map", cmd.index("-map") + 1) + 1] == "1:a"
    assert cmd[cmd.index("-c:v") + 1] == "libx264"
    assert result.video_path == tmp_path / "out" / "video.mp4"
    assert not premixed.exists()  # 中間の音は消す (dev.keep_temp_files が false)


# ---------------------------------------------------------------------------
# 本物の ffmpeg で通す (Mac。libx264・drawtext と、日付の drawtext 用の字体が要る)
# ---------------------------------------------------------------------------
def _font_dir() -> Path | None:
    import os

    from services import render_fonts as rf

    for candidate in (os.environ.get("ARG_TEST_FONT_DIR"), str(Path.home() / "radio-fonts")):
        if candidate and (Path(candidate) / rf.REGULAR_FILE_NAME).is_file():
            return Path(candidate)
    return None


def _find_ffmpeg() -> tuple[str | None, str]:
    """libx264 と drawtext の入った ffmpeg (Homebrew の ffmpeg には drawtext が無いので ffmpeg-full を先に見る)。"""
    import shutil
    import subprocess

    notes = []
    for candidate in ("/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg", shutil.which("ffmpeg")):
        if not candidate or not Path(candidate).is_file():
            continue
        enc = subprocess.run([candidate, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
        flt = subprocess.run([candidate, "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        lacks = [name for name, ok in (("libx264", "libx264" in enc), ("drawtext", " drawtext " in flt)) if not ok]
        if not lacks:
            return candidate, ""
        notes.append(f"{candidate} に {'・'.join(lacks)} が無い")
    return None, " / ".join(notes) or "ffmpeg が無い"


FFMPEG, _FFMPEG_NOTE = _find_ffmpeg()
_MISSING = "BIZ UDPGothic が無い" if _font_dir() is None else _FFMPEG_NOTE


@pytest.mark.skipif(bool(_MISSING), reason=f"Mac の書き出しの環境だけ ({_MISSING})")
def test_single_image_fixed_gain_with_real_ffmpeg(mock_app_config, tmp_path, monkeypatch):
    """overlay を重ね、固定利得のミックス (master は切) の 1 枚画像の経路を本物の ffmpeg で書き出す。"""
    import json
    import subprocess

    from services.audio_finishing.loudness import measure_file

    monkeypatch.setenv("ARG_FONT_DIR", str(_font_dir()))
    lavfi = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi"]
    subprocess.run([*lavfi, "-i", "sine=frequency=440:duration=6", "-ar", "48000", str(tmp_path / "voice.wav")], check=True)
    subprocess.run([*lavfi, "-i", "sine=frequency=220:duration=2", "-ar", "48000", str(tmp_path / "bgm.mp3")], check=True)
    subprocess.run([*lavfi, "-i", "color=c=blue:s=640x360", "-frames:v", "1", str(tmp_path / "bg.png")], check=True)

    yc = _yaml(MAC_RENDER, MAC_AUDIO)
    yc.video_renderer.master.enabled = False  # iZotope を使わない (Ozone の経路は 030 の試験で見る)
    yc.video_renderer.output_resolution = "640x360"
    renderer = _renderer(mock_app_config, yc)
    renderer.ffmpeg_path = renderer.audio_track_renderer.ffmpeg_path = FFMPEG
    synthesis = SynthesisResult(audio_path=tmp_path / "voice.wav", subtitle_path=tmp_path / "none.ass", total_duration_sec=6.0)

    import asyncio

    result = asyncio.run(renderer._render_single_image(
        synthesis_result=synthesis, background_image=tmp_path / "bg.png", bgm_file=tmp_path / "bgm.mp3",
        output_path=tmp_path / "out" / "video.mp4", subtitle_path=tmp_path / "none.ass", chapters=[],
    ))
    assert result.video_path.is_file() and result.file_size_mb > 0
    probe = subprocess.run(
        [str(Path(FFMPEG).with_name("ffprobe")), "-v", "error", "-show_entries", "stream=codec_name", "-of", "json", str(result.video_path)],
        capture_output=True, text=True, check=True,
    )
    codecs = sorted(s["codec_name"] for s in json.loads(probe.stdout)["streams"])
    assert codecs == ["aac", "h264"]
    # 固定利得のミックスを通った記録 (声のファイルの隣) と、loudnorm での仕上げ
    report = json.loads((tmp_path / "audio_mix_report.json").read_text(encoding="utf-8"))
    assert report["mode"] == "fixed_gain" and report["finish"] == "loudnorm"
    assert not (tmp_path / "out" / "video.audio_track.wav").exists()
    assert -20.0 < measure_file(result.video_path, ffmpeg=FFMPEG).integrated_lufs < -10.0
