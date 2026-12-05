"""ミックスの仕上げ (ブリーフ 030、Ozone 12。Mac だけ)

ミックス (f32le の生データ) を premaster_lufs にそろえ、Ozone の Dynamic EQ → Maximizer に通す。
AAC (mux と同じビットレート) にしてから統合ラウドネスと True Peak を測り、外れていれば
Maximizer の input gain (ラウドネス) と天井 (True Peak) を 1 回だけ合わせ直す。
長さは変えない。結果は pcm_s16le の wav (今の audio_track.wav と同じ形) で書く。
"""
from __future__ import annotations

import logging
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

from .loudness import db_to_gain, find_ffmpeg, measure_array, measure_file, read_f32le, write_f32le
from .plugin_host import (
    PluginError,
    as_float,
    build_board,
    get_param,
    measure_latency,
    process_aligned,
    set_params,
)

logger = logging.getLogger(__name__)


def _ffmpeg(cmd: list[str], what: str) -> None:
    proc = subprocess.run(cmd, capture_output=True, timeout=3600)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(f"{what} に失敗 ({proc.returncode}):\n{err[-2000:]}")


def _encode_aac(raw: Path, sr: int, ch: int, out: Path, bitrate: str, ffmpeg: str) -> None:
    _ffmpeg(
        [ffmpeg, "-y", "-hide_banner", "-f", "f32le", "-ar", str(sr), "-ac", str(ch), "-i", str(raw),
         "-c:a", "aac", "-b:a", bitrate, str(out)],
        "AAC への書き出し (測るため)",
    )


def master_mix(
    premaster_raw: Path,
    sample_rate: int,
    channels: int,
    output_wav: Path,
    cfg,
    ffmpeg: Optional[str] = None,
    work_dir: Optional[Path] = None,
) -> dict:
    """premaster_raw (f32le) を仕上げて output_wav に書く。記録の dict を返す。"""
    import numpy as np

    ffmpeg = ffmpeg or find_ffmpeg()
    started = time.time()
    sr, ch = int(sample_rate), int(channels)
    x = read_f32le(premaster_raw, ch)

    pre = measure_array(x, sr, ffmpeg=ffmpeg, work_dir=work_dir)
    if not np.isfinite(pre.integrated_lufs):
        raise PluginError(f"ミックスの大きさを測れない ({pre.integrated_lufs})")
    pre_gain_db = float(cfg.premaster_lufs) - pre.integrated_lufs
    x = x * db_to_gain(pre_gain_db)

    board, records = build_board(cfg.chain, cfg.plugin_dir, strict=cfg.strict_readback)
    if not (0 <= cfg.maximizer_stage < len(board)):
        raise PluginError(f"master.maximizer_stage={cfg.maximizer_stage} が chain の外")
    maximizer = board[cfg.maximizer_stage]
    label = cfg.chain[cfg.maximizer_stage].plugin
    input_gain = as_float(get_param(maximizer, cfg.maximizer_input_gain_param, label))
    ceiling = as_float(get_param(maximizer, cfg.maximizer_ceiling_param, label))

    report: dict = {
        "premaster_measured_lufs": round(pre.integrated_lufs, 2),
        "premaster_gain_db": round(pre_gain_db, 2),
        "stages": records,
        "passes": [],
    }

    with tempfile.TemporaryDirectory(dir=str(work_dir) if work_dir else None) as tmp:
        tmpdir = Path(tmp)
        out_raw = tmpdir / "mastered.f32"
        aac = tmpdir / "check.m4a"

        def run_pass(gain_db: float, ceil_db: float) -> dict:
            set_params(maximizer, {cfg.maximizer_input_gain_param: gain_db,
                                   cfg.maximizer_ceiling_param: ceil_db},
                       label, strict=cfg.strict_readback)
            lag = measure_latency(board, sr, channels=ch)
            lag_info: dict = {}
            y = process_aligned(board, x, sr, lag=lag, info=lag_info)
            write_f32le(y, out_raw)
            _encode_aac(out_raw, sr, ch, aac, cfg.aac_bitrate, ffmpeg)
            wav_m = measure_file(out_raw, ffmpeg=ffmpeg, raw_format=(sr, ch))
            aac_m = measure_file(aac, ffmpeg=ffmpeg)
            result = {
                "maximizer_input_gain_db": round(gain_db, 2),
                "maximizer_ceiling_db": round(ceil_db, 2),
                "latency_samples": lag,
                "residual_lag_samples": lag_info.get("residual_lag", 0),
                "wav_lufs": round(wav_m.integrated_lufs, 2),
                "wav_true_peak_dbtp": wav_m.true_peak_dbtp,
                "aac_lufs": round(aac_m.integrated_lufs, 2),
                "aac_true_peak_dbtp": aac_m.true_peak_dbtp,
            }
            report["passes"].append(result)
            return result

        first = run_pass(input_gain, ceiling)
        lufs_off = float(cfg.target_lufs) - first["aac_lufs"]
        tp = first["aac_true_peak_dbtp"]
        tp_over = (tp - float(cfg.max_true_peak_dbtp)) if tp is not None else 0.0
        final = first
        if abs(lufs_off) > float(cfg.target_tolerance_lu) or tp_over > 0:
            new_gain = input_gain + (lufs_off if abs(lufs_off) > float(cfg.target_tolerance_lu) else 0.0)
            new_ceiling = ceiling - (tp_over + 0.1 if tp_over > 0 else 0.0)
            logger.info(
                f"master: 1 回目 {first['aac_lufs']} LUFS / TP {tp} dBTP → "
                f"input gain {input_gain:.2f} → {new_gain:.2f} dB, 天井 {ceiling:.2f} → {new_ceiling:.2f} dB で通し直す"
            )
            final = run_pass(new_gain, new_ceiling)

        ok_lufs = abs(float(cfg.target_lufs) - final["aac_lufs"]) <= float(cfg.target_tolerance_lu)
        ok_tp = final["aac_true_peak_dbtp"] is None or final["aac_true_peak_dbtp"] <= float(cfg.max_true_peak_dbtp)
        report["within_spec"] = bool(ok_lufs and ok_tp)
        if not report["within_spec"]:
            logger.warning(
                f"master: 合わせ直しても外れている ({final['aac_lufs']} LUFS / TP {final['aac_true_peak_dbtp']} dBTP)"
            )

        output_wav = Path(output_wav)
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        _ffmpeg(
            [ffmpeg, "-y", "-hide_banner", "-f", "f32le", "-ar", str(sr), "-ac", str(ch), "-i", str(out_raw),
             "-c:a", "pcm_s16le", "-ar", str(sr), "-ac", str(ch), str(output_wav)],
            "仕上げた音の wav 書き出し",
        )

    report["seconds"] = round(time.time() - started, 1)
    return report
