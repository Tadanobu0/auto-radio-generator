"""iZotope の VST3 を pedalboard で読み、決めた値で動かす (ブリーフ 030、Mac だけ)

- pedalboard はここの関数の中でだけ import する (Windows で import しない)
- 読めない・名前が合わない・値が入らないときは PluginError で止める
  (黙って今の作りに戻すと、気付かないまま音が変わるため)
- 遅れ (latency) は、インパルスを通して出てくる位置を測って詰める。長さは変えない
"""
from __future__ import annotations

import difflib
import logging
import re
from pathlib import Path
from typing import Any, Optional, Sequence

logger = logging.getLogger(__name__)


class PluginError(RuntimeError):
    pass


def import_pedalboard():
    try:
        import pedalboard  # noqa: F401
    except Exception as e:  # ImportError のほか、ネイティブの読み込みの失敗も
        raise PluginError(
            "pedalboard を import できない (iZotope の仕上げは Mac で pip install pedalboard が要る): "
            f"{type(e).__name__}: {e}"
        ) from e
    return pedalboard


def normalize_name(name: str) -> str:
    """大文字小文字・空白・記号の違いを同じにする ("C1 B1 Threshold" == "c1_b1_threshold")。"""
    return re.sub(r"[^0-9a-z]+", "_", str(name).lower()).strip("_")


def compact_name(name: str) -> str:
    """区切りも無視した形 ("De-esser" == "deesser" == "DeEsser")。"""
    return re.sub(r"[^0-9a-z]+", "", str(name).lower())


# pedalboard は単位のあるパラメータの名前の尻に単位を付ける (threshold → threshold_db)
_UNIT_SUFFIXES = ("db", "hz", "khz", "ms", "s", "pct", "percent", "lu", "lufs")


def _name_keys(name: str) -> list[str]:
    norm = normalize_name(name)
    keys = [compact_name(norm)]
    for suffix in _UNIT_SUFFIXES:
        if norm.endswith("_" + suffix):
            keys.append(compact_name(norm[: -len(suffix) - 1]))
    return keys


def resolve_plugin_path(plugin: str, plugin_dir: str | Path) -> Path:
    """"Nectar 5 Equalizer" → /Library/Audio/Plug-Ins/VST3/.../Nectar 5 Equalizer.vst3。

    パス (/ を含むか .vst3 で終わる) ならそのまま。名前なら plugin_dir の下 (2 階層まで) で、
    拡張子を除いた名前が同じもの (大文字小文字・記号の違いと先頭の "iZotope " は無視) を探す。
    """
    text = str(plugin)
    if "/" in text or text.lower().endswith(".vst3"):
        path = Path(text).expanduser()
        if not path.is_absolute():
            path = Path(plugin_dir) / path
        if not path.exists():
            raise PluginError(f"プラグインが無い: {path}")
        return path

    base = Path(plugin_dir).expanduser()
    if not base.is_dir():
        raise PluginError(f"VST3 のフォルダが無い: {base}")
    want = compact_name(text)
    candidates = sorted(base.glob("*.vst3")) + sorted(base.glob("*/*.vst3"))
    for path in candidates:
        stem = compact_name(path.stem)
        if stem == want or stem == "izotope" + want or "izotope" + stem == want:
            return path
    names = sorted(p.stem for p in candidates)
    close = difflib.get_close_matches(text, names, n=5, cutoff=0.4)
    raise PluginError(
        f"プラグイン {text!r} が {base} に無い。近い名前: {close or names[:20]}"
    )


def _param_index(plugin) -> dict[str, str]:
    """正規化した名前 → pedalboard の属性名。属性名と画面の名前の両方で引けるようにする。"""
    index: dict[str, str] = {}
    params = getattr(plugin, "parameters", {}) or {}
    # 属性名そのものを先に (単位を落とした形より優先)
    for attr in params:
        index.setdefault(compact_name(attr), attr)
    for attr, param in params.items():
        for key in _name_keys(attr)[1:]:
            index.setdefault(key, attr)
        display = getattr(param, "name", None)
        if display:
            for key in _name_keys(display):
                index.setdefault(key, attr)
    return index


def resolve_param(plugin, name: str, label: str = "") -> str:
    index = _param_index(plugin)
    attr = None
    for key in _name_keys(name):
        attr = index.get(key)
        if attr is not None:
            break
    if attr is None:
        names = sorted(getattr(plugin, "parameters", {}).keys())
        close = difflib.get_close_matches(normalize_name(name), names, n=8, cutoff=0.3)
        raise PluginError(
            f"{label}: パラメータ {name!r} が無い。近い名前: {close}。"
            f" 全部の名前は scripts/izotope_params.py で出せる"
        )
    return attr


def _same_value(want: Any, got: Any) -> bool:
    if isinstance(want, bool):
        if isinstance(got, bool):
            return got == want
        text = str(got).strip().lower()
        return text in (("on", "true", "1", "yes", "enabled") if want else ("off", "false", "0", "no", "disabled"))
    if isinstance(want, (int, float)):
        try:
            g = float(got)
        except (TypeError, ValueError):
            # "79.9 Hz" のように単位付きの文字で返るときは頭の数を読む
            m = re.match(r"\s*([-+]?\d+(?:\.\d+)?)", str(got))
            if not m:
                return False
            g = float(m.group(1))
        return abs(g - float(want)) <= max(0.05, abs(float(want)) * 0.02)
    return normalize_name(str(got)) == normalize_name(str(want))


def set_params(plugin, params: dict, label: str, strict: bool = True) -> dict:
    """値を入れて読み戻す。返り値は {設定の名前: {"attr", "want", "got"}}。"""
    applied: dict = {}
    for name, want in (params or {}).items():
        attr = resolve_param(plugin, name, label)
        try:
            setattr(plugin, attr, want)
        except Exception as e:
            raise PluginError(f"{label}: {name}={want!r} を入れられない ({type(e).__name__}: {e})") from e
        try:
            got = getattr(plugin, attr)
        except Exception:  # 読み戻せないものは記録だけ
            got = None
        applied[name] = {"attr": attr, "want": want, "got": got if isinstance(got, (int, float, str, bool)) else str(got)}
        if got is not None and not _same_value(want, got):
            message = f"{label}: {name} に {want!r} を入れたが {got!r} になった"
            if strict:
                raise PluginError(message)
            logger.warning(message)
    return applied


def get_param(plugin, name: str, label: str = ""):
    return getattr(plugin, resolve_param(plugin, name, label))


def as_float(value) -> float:
    """数か、"2.5 dB" のような単位付きの文字を float にする。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        m = re.match(r"\s*([-+]?\d+(?:\.\d+)?)", str(value))
        if not m:
            raise PluginError(f"数として読めない値: {value!r}")
        return float(m.group(1))


def load_stage(stage, plugin_dir: str | Path, strict: bool = True):
    """PluginStageConfig 1 段を読み、値を入れる。(plugin, 記録)。"""
    pb = import_pedalboard()
    path = resolve_plugin_path(stage.plugin, plugin_dir)
    label = f"{stage.plugin}"
    try:
        if getattr(stage, "plugin_name", None):
            plugin = pb.load_plugin(str(path), plugin_name=stage.plugin_name)
        else:
            plugin = pb.load_plugin(str(path))
    except Exception as e:
        raise PluginError(f"{label}: 読み込めない ({path}): {type(e).__name__}: {e}") from e
    applied = set_params(plugin, stage.params, label, strict=strict)
    return plugin, {"plugin": stage.plugin, "path": str(path), "params": applied}


def build_board(stages: Sequence, plugin_dir: str | Path, strict: bool = True):
    """段の並びから Pedalboard を作る。(board, 段ごとの記録)。"""
    pb = import_pedalboard()
    if not stages:
        raise PluginError("チェーンの段が 1 つも無い (config の chains / chain を見る)")
    plugins = []
    records = []
    for stage in stages:
        plugin, record = load_stage(stage, plugin_dir, strict=strict)
        plugins.append(plugin)
        records.append(record)
    return pb.Pedalboard(plugins), records


def _run(board, audio, sample_rate: int):
    import numpy as np

    out = board(np.ascontiguousarray(audio, dtype=np.float32), float(sample_rate), reset=True)
    return np.asarray(out, dtype=np.float32)


def measure_latency(board, sample_rate: int, channels: int = 2) -> int:
    """インパルスを通して、出てくる位置のずれ (samples) を測る。pedalboard が補正済みなら 0。"""
    import numpy as np

    n = int(sample_rate * 3)
    at = int(sample_rate * 0.5)
    probe = np.zeros((channels, n), dtype=np.float32)
    probe[:, at] = 0.25
    out = _run(board, probe, sample_rate)
    energy = np.abs(out).sum(axis=0)
    if not np.isfinite(energy).all() or energy.max() <= 0:
        raise PluginError("遅れを測れない (インパルスを通すと音が出ない)")
    lag = int(np.argmax(energy)) - at
    if abs(lag) > int(sample_rate * 0.5):
        raise PluginError(f"遅れが大きすぎる ({lag} samples)。チェーンを見直す")
    return lag


def residual_lag(x, y, sample_rate: int, win_sec: float = 20.0, max_lag: int = 8192) -> int:
    """y が x より何サンプル遅れているか (一番大きい win_sec の窓の相互相関の最大)。

    field-restore 052 (lur_build.py の lag_of) と同じ測り方。pedalboard が報告の遅れを戻した後にも
    ずれが残るプラグインがある (052 の residual_lag_samples。030 の組み直しで声が約 9 ms 遅れた)。
    """
    import numpy as np

    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    win = int(win_sec * sample_rate)
    if len(x) < win + 2 * max_lag:
        win = max(0, len(x) - 2 * max_lag)
    if win < sample_rate // 10:
        return 0
    step = max(1, sample_rate // 10)
    e = np.add.reduceat(x ** 2, np.arange(0, len(x), step))
    k = np.convolve(e, np.ones(max(1, win // step)), mode="valid")
    lo = max_lag // step + 1
    hi = len(k) - (max_lag // step + 2) - win // step
    at = (lo + int(np.argmax(k[lo:hi]))) * step if hi > lo else max_lag
    at = min(max(at, max_lag), len(x) - win - max_lag)
    a = x[at: at + win]
    b = y[at - max_lag: at + win + max_lag]
    size = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    c = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)[: len(b) - len(a) + 1]
    return int(np.argmax(c)) - max_lag


def shift_back(y, lag: int):
    """lag サンプル遅れた y を前へ詰める (負なら後ろへ)。長さは変えず、空いた所は 0。"""
    import numpy as np

    if lag == 0:
        return y
    out = np.zeros_like(y)
    if lag > 0:
        out[..., :-lag] = y[..., lag:]
    else:
        out[..., -lag:] = y[..., :lag]
    return out


_RESIDUAL_MAX = 8192


def process_aligned(
    board,
    audio,
    sample_rate: int,
    lag: Optional[int] = None,
    tail_sec: float = 1.0,
    correct_residual: bool = True,
    info: Optional[dict] = None,
):
    """チェーンに通し、遅れを詰めて元と同じ長さで返す。audio は (channels, n)。

    遅れはまずインパルスで測った分 (lag) を詰め、残ったずれを入力との相互相関で測って詰める
    (correct_residual)。info を渡すと {"impulse_lag", "residual_lag"} を入れる。
    """
    import numpy as np

    audio = np.asarray(audio, dtype=np.float32)
    channels, n = audio.shape
    if lag is None:
        lag = measure_latency(board, sample_rate, channels)
    tail = int(sample_rate * tail_sec) + max(0, lag) + _RESIDUAL_MAX
    head = max(0, -lag) + _RESIDUAL_MAX
    padded = np.concatenate(
        [np.zeros((channels, head), np.float32), audio, np.zeros((channels, tail), np.float32)], axis=1
    )
    out = _run(board, padded, sample_rate)
    start = head + lag
    result = out[:, start:start + n]
    residual = 0
    if correct_residual:
        residual = residual_lag(audio.mean(axis=0), result.mean(axis=0), sample_rate, max_lag=_RESIDUAL_MAX)
        if residual:
            start += residual
            result = out[:, start:start + n]
    if info is not None:
        info["impulse_lag"] = int(lag)
        info["residual_lag"] = int(residual)
    if result.shape[1] != n:
        raise PluginError(f"チェーンの後の長さが合わない ({result.shape[1]} != {n})")
    return np.ascontiguousarray(result)
