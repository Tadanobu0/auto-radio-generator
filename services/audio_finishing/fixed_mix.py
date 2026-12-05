"""声・BGM・ジングルを決めた利得で足す (ブリーフ 030。Windows でも使う)

amix の自動の割り算 (入力の数で割り、ジングルが終わると割り直す) をやめ、
声を基準に BGM・ジングルの利得をファイルの統合ラウドネスから決める。
- BGM: 声の統合ラウドネス + bgm_rel_voice_lu (052 の実測で今の mp4 は -14.29 LU)
- ジングル: 声の統合ラウドネス + jingle_rel_voice_lu (-3 LU)
ジングル中の BGM のダッキング (bgm_ducking_level / bgm_volume 倍)・フェードは今までどおり。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence


@dataclass
class MixGains:
    voice_lufs: float
    bgm_lufs: float
    bgm_gain_db: float
    jingle_lufs: list[float] = field(default_factory=list)
    jingle_gain_db: list[float] = field(default_factory=list)


def plan_gains(voice_lufs: float, bgm_lufs: float, jingle_lufs: Sequence[float], mix_cfg) -> MixGains:
    bgm_gain = (voice_lufs + float(mix_cfg.bgm_rel_voice_lu)) - bgm_lufs
    jingle_target = voice_lufs + float(mix_cfg.jingle_rel_voice_lu)
    return MixGains(
        voice_lufs=voice_lufs,
        bgm_lufs=bgm_lufs,
        bgm_gain_db=bgm_gain,
        jingle_lufs=list(jingle_lufs),
        jingle_gain_db=[jingle_target - j for j in jingle_lufs],
    )


def _lin(db: float) -> str:
    return f"{10.0 ** (db / 20.0):.6f}"


def ducking_multiplier(bgm_volume: float, ducking_level: float) -> float:
    """今の _build_bgm_filter と同じ守りで、ジングル中に BGM に掛ける倍率。"""
    normal = bgm_volume if bgm_volume > 0 else 0.15
    duck = ducking_level if ducking_level >= 0 else 0.04
    if duck >= normal:
        duck = normal * 0.25
    return duck / normal


def build_fixed_mix_filter(
    gains: MixGains,
    jingle_delays_ms: Sequence[int],
    total_duration_sec: float,
    fade_in_sec: float,
    fade_out_sec: float,
    jingle_periods: Sequence[tuple[float, float]] = (),
    duck_multiplier: Optional[float] = None,
    finish: str = "loudnorm",
) -> str:
    """filter_complex の文字列。入力は [0]=声 / [1]=BGM (ループ) / [2..]=ジングル。出力は [aout]。

    finish="loudnorm" なら今までどおりの 1 パスの loudnorm、"none" なら足しただけ (Ozone に渡す)。
    """
    fade_out_start = max(0.0, total_duration_sec - fade_out_sec)
    bgm = f"[1:a]volume={_lin(gains.bgm_gain_db)}"
    if jingle_periods and duck_multiplier is not None:
        between = "+".join(f"between(t,{s},{e})" for s, e in jingle_periods)
        bgm += f",volume={duck_multiplier:.6f}:enable='{between}'"
    bgm += f",afade=t=in:st=0:d={fade_in_sec},afade=t=out:st={fade_out_start}:d={fade_out_sec}[bgm]"
    parts = [bgm]

    inputs = ["[0:a]", "[bgm]"]
    for i, delay in enumerate(jingle_delays_ms):
        gain_db = gains.jingle_gain_db[i]
        parts.append(f"[{i + 2}:a]adelay=delays={int(delay)}|{int(delay)},volume={_lin(gain_db)}[jingle{i}]")
        inputs.append(f"[jingle{i}]")

    parts.append(f"{''.join(inputs)}amix=inputs={len(inputs)}:duration=first:normalize=0[mixed]")
    if finish == "loudnorm":
        parts.append("[mixed]loudnorm=I=-14:TP=-1:LRA=11[aout]")
    else:
        parts.append("[mixed]anull[aout]")
    return ";".join(parts)
