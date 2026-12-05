"""ffmpeg の ebur128 で統合ラウドネス・True Peak を測る (ブリーフ 030)

Windows でも Mac でも使う (ffmpeg だけ。numpy は配列を測るときだけ)。
"""
from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_NUM = r"(-?inf|-?\d+(?:\.\d+)?)"
_I_RE = re.compile(r"^\s*I:\s+" + _NUM + r"\s+LUFS", re.M)
_LRA_RE = re.compile(r"^\s*LRA:\s+" + _NUM + r"\s+LU", re.M)
_PEAK_RE = re.compile(r"^\s*Peak:\s+" + _NUM + r"\s+dBFS", re.M)


class LoudnessError(RuntimeError):
    pass


@dataclass
class Loudness:
    integrated_lufs: float
    true_peak_dbtp: Optional[float] = None
    lra_lu: Optional[float] = None


def find_ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def _to_float(text: str) -> float:
    return -math.inf if text.endswith("inf") else float(text)


def parse_ebur128_summary(stderr: str) -> Loudness:
    """ebur128 の Summary から I / LRA / True peak を読む。"""
    pos = stderr.rfind("Summary:")
    text = stderr[pos:] if pos >= 0 else stderr
    m_i = _I_RE.search(text)
    if not m_i:
        raise LoudnessError("ebur128 の Summary に I: が無い")
    m_lra = _LRA_RE.search(text)
    m_peak = _PEAK_RE.search(text)
    return Loudness(
        integrated_lufs=_to_float(m_i.group(1)),
        true_peak_dbtp=_to_float(m_peak.group(1)) if m_peak else None,
        lra_lu=_to_float(m_lra.group(1)) if m_lra else None,
    )


def measure_file(
    path: Path | str,
    ffmpeg: Optional[str] = None,
    true_peak: bool = True,
    raw_format: Optional[tuple[int, int]] = None,
    timeout_sec: float = 1800,
) -> Loudness:
    """ファイル全体の統合ラウドネス (と True Peak)。

    raw_format=(sample_rate, channels) なら、f32le の生データとして読む。
    """
    cmd = [ffmpeg or find_ffmpeg(), "-nostats", "-hide_banner"]
    if raw_format is not None:
        sr, ch = raw_format
        cmd += ["-f", "f32le", "-ar", str(int(sr)), "-ac", str(int(ch))]
    cmd += [
        "-i", str(path),
        "-map", "0:a:0",
        "-af", "ebur128=peak=" + ("true" if true_peak else "none"),
        "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout_sec)
    stderr = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise LoudnessError(f"ffmpeg ebur128 が失敗 ({proc.returncode}): {path}\n{stderr[-2000:]}")
    return parse_ebur128_summary(stderr)


def write_f32le(samples, path: Path | str) -> None:
    """(channels, n) か (n,) の float 配列を f32le の生データ (インターリーブ) で書く。"""
    import numpy as np

    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[np.newaxis, :]
    np.ascontiguousarray(arr.T).astype("<f4").tofile(str(path))


def read_f32le(path: Path | str, channels: int):
    """f32le の生データを (channels, n) の配列で読む。"""
    import numpy as np

    flat = np.fromfile(str(path), dtype="<f4")
    return flat.reshape(-1, int(channels)).T.copy()


def measure_array(
    samples,
    sample_rate: int,
    ffmpeg: Optional[str] = None,
    true_peak: bool = True,
    work_dir: Optional[Path] = None,
) -> Loudness:
    """(channels, n) か (n,) の float 配列を測る (一時ファイルに書いて ebur128)。"""
    import numpy as np

    arr = np.asarray(samples, dtype=np.float32)
    channels = 1 if arr.ndim == 1 else arr.shape[0]
    with tempfile.TemporaryDirectory(dir=str(work_dir) if work_dir else None) as tmp:
        raw = Path(tmp) / "measure.f32"
        write_f32le(arr, raw)
        return measure_file(raw, ffmpeg=ffmpeg, true_peak=true_peak, raw_format=(sample_rate, channels))


def db_to_gain(db: float) -> float:
    return float(10.0 ** (db / 20.0))
