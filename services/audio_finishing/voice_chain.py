"""話者ごとの声の仕上げ (ブリーフ 030、iZotope。Mac だけ)

話者ごとに、その話者の発話だけを番組の時間どおりに並べた音を作り (ほかは無音)、
input_lufs にそろえてチェーンに通し、output_lufs に戻してから、発話の区間を切り戻す。
発話ごとに通すとコンプレッサーなどの状態が発話ごとに途切れるため (052 と同じ形)。

発話の長さ (frames) は変えない。字幕・チャプターの時刻はそのまま使える。
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Optional, Sequence

from pydub import AudioSegment

from .loudness import db_to_gain, measure_array
from .plugin_host import PluginError, build_board, measure_latency, process_aligned

logger = logging.getLogger(__name__)

ROLE_FOR_SPEAKER = {"A": "main", "B": "sub"}


def role_of(speaker: str) -> str:
    return ROLE_FOR_SPEAKER.get(str(speaker), "sub")


def _to_float(audio: AudioSegment):
    import numpy as np

    if audio.sample_width != 2 or audio.channels != 1:
        raise PluginError(
            f"発話の wav が 16bit モノラルでない (sample_width={audio.sample_width}, channels={audio.channels})"
        )
    return np.frombuffer(audio.raw_data, dtype="<i2").astype(np.float32) / 32768.0


def _to_segment(samples, sample_rate: int) -> tuple[AudioSegment, int]:
    import numpy as np

    clipped = int(np.count_nonzero(np.abs(samples) > 32767.0 / 32768.0))
    pcm = np.clip(np.round(samples * 32768.0), -32768, 32767).astype("<i2")
    return AudioSegment(data=pcm.tobytes(), sample_width=2, frame_rate=sample_rate, channels=1), clipped


def _smooth_phrases(samples: list, idxs: list[int], sr: int, cfg, role: str, ffmpeg, work_dir) -> list[dict]:
    """発話ごとの大きさの揺れを、平均との差の factor 倍だけ戻す (±phrase_smooth_max_db まで)。samples を書き換える。

    052 の B (field-restore scripts/lur_build.py の UTT_SMOOTH / UTT_MAX_DB) と同じ: 発話の統合ラウドネスの
    平均 (LUFS の算術平均) との差 d に対して利得 clip(-factor * d, ±max)。0.5 秒より短い発話は測らず触らない。
    """
    import numpy as np

    factor = float((getattr(cfg, "phrase_smooth", None) or {}).get(role, 0.0))
    if factor <= 0:
        return []
    limit = float(getattr(cfg, "phrase_smooth_max_db", 2.0))
    measured = []
    for i in idxs:
        if len(samples[i]) <= sr // 2:
            continue
        lufs = measure_array(samples[i], sr, ffmpeg=ffmpeg, true_peak=False, work_dir=work_dir).integrated_lufs
        if np.isfinite(lufs):
            measured.append((i, lufs))
    if not measured:
        return []
    mean = float(np.mean([l for _, l in measured]))
    rows = []
    for i, lufs in measured:
        gain_db = float(np.clip(-factor * (lufs - mean), -limit, limit))
        samples[i] = samples[i] * db_to_gain(gain_db)
        rows.append({"phrase": i, "lufs": round(lufs, 2), "gain_db": round(gain_db, 2)})
    return rows


def apply_voice_chain(
    phrase_data: Sequence[tuple],
    starts_ms: Sequence[int],
    cfg,
    ffmpeg: Optional[str] = None,
    work_dir: Optional[Path] = None,
) -> tuple[list[tuple], dict]:
    """phrase_data の音を話者ごとのチェーンに通したものに差し替える。

    Args:
        phrase_data: (audio, start_ms, end_ms, text, speaker) の並び
        starts_ms: 発話ごとの番組の中の位置 (ms。build_layout の start_ms)。並べるのに使う
        cfg: VoiceChainConfig

    Returns:
        (差し替えた phrase_data, 記録)。記録は話者ごとの測った値・利得・遅れ・パラメータ。
    """
    import numpy as np

    sr = int(cfg.sample_rate)
    report: dict = {"sample_rate": sr, "input_lufs": cfg.input_lufs, "output_lufs": cfg.output_lufs, "roles": {}}
    if not phrase_data:
        return list(phrase_data), report
    if len(starts_ms) != len(phrase_data):
        raise PluginError(f"発話の位置の数が合わない ({len(starts_ms)} != {len(phrase_data)})")

    for item in phrase_data:
        if int(item[0].frame_rate) != sr:
            raise PluginError(
                f"発話の wav が {item[0].frame_rate} Hz (チェーンは {sr} Hz。VOICEVOX の outputSamplingRate を見る)"
            )

    samples = [_to_float(item[0]) for item in phrase_data]
    offsets = [int(round(s * sr / 1000)) for s in starts_ms]
    total = max(o + len(x) for o, x in zip(offsets, samples))

    new_audio: list[Optional[AudioSegment]] = [None] * len(phrase_data)
    roles = sorted({role_of(item[4]) for item in phrase_data})
    for role in roles:
        started = time.time()
        stages = (cfg.chains or {}).get(role)
        if not stages:
            raise PluginError(f"voice_chain.chains に {role!r} の段が無い")
        idxs = [i for i, item in enumerate(phrase_data) if role_of(item[4]) == role]
        smooth_rows = _smooth_phrases(samples, idxs, sr, cfg, role, ffmpeg, work_dir)
        track = np.zeros(total, dtype=np.float32)
        for i in idxs:
            track[offsets[i]:offsets[i] + len(samples[i])] = samples[i]

        before = measure_array(track, sr, ffmpeg=ffmpeg, work_dir=work_dir)
        if not np.isfinite(before.integrated_lufs):
            raise PluginError(f"{role}: 声の大きさを測れない ({before.integrated_lufs})")
        in_gain_db = float(cfg.input_lufs) - before.integrated_lufs
        x = track * db_to_gain(in_gain_db)

        board, records = build_board(stages, cfg.plugin_dir, strict=cfg.strict_readback)
        stereo = np.stack([x, x])
        lag = measure_latency(board, sr, channels=2)
        lag_info: dict = {}
        y = process_aligned(board, stereo, sr, lag=lag, info=lag_info).mean(axis=0)

        after = measure_array(y, sr, ffmpeg=ffmpeg, work_dir=work_dir)
        if not np.isfinite(after.integrated_lufs):
            raise PluginError(f"{role}: チェーンの後の大きさを測れない ({after.integrated_lufs})")
        out_gain_db = float(cfg.output_lufs) - after.integrated_lufs
        y = y * db_to_gain(out_gain_db)

        clipped_total = 0
        for i in idxs:
            seg, clipped = _to_segment(y[offsets[i]:offsets[i] + len(samples[i])], sr)
            clipped_total += clipped
            new_audio[i] = seg
        if clipped_total:
            logger.warning(f"voice_chain {role}: {clipped_total} samples が 16bit で頭打ちになった")

        report["roles"][role] = {
            "phrases": len(idxs),
            "measured_before_lufs": round(before.integrated_lufs, 2),
            "input_gain_db": round(in_gain_db, 2),
            "measured_after_chain_lufs": round(after.integrated_lufs, 2),
            "output_gain_db": round(out_gain_db, 2),
            "latency_samples": lag,
            "residual_lag_samples": lag_info.get("residual_lag", 0),
            "phrase_smooth": smooth_rows,
            "clipped_samples": clipped_total,
            "stages": records,
            "seconds": round(time.time() - started, 1),
        }

    out = []
    for i, item in enumerate(phrase_data):
        seg = new_audio[i]
        if seg is None or seg.frame_count() != item[0].frame_count():
            raise PluginError(f"発話 {i} の長さが変わった")
        out.append((seg,) + tuple(item[1:]))
    return out, report
