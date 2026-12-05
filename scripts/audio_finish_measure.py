"""音の仕上がりを測る (ブリーフ 030 の確かめ。052 の C + 間の規則の数値と並べるため)

使い方 (ARG の直下で。ffmpeg が要る):
    python scripts/audio_finish_measure.py --audio <out>/audio.m4a \
        --voice <out>/audio/combined_audio.wav --ass <out>/audio/subtitles.ass [--json 結果.json]

測るもの:
- 出来上がり (--audio。mp4 / m4a / wav): 統合ラウドネス・True Peak・長さ
- 声 (--voice) を字幕 (--ass) の発話の区間で切って: 話者別の統合ラウドネスと差・発話ごとの SD
- 発話の間 (声の尻から次の声の頭。-50 dBFS・5 ms で判定): 話者交代 / 同じ話者 / 章の切れ目らしい所
- 字幕と声のずれ: 字幕の頭から声の頭まで (ms) の中央値と、中央値から一番離れた所
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.audio_finishing.loudness import find_ffmpeg, measure_array, measure_file  # noqa: E402

SR = 48000
_DIALOGUE = re.compile(r"^Dialogue:\s*(\d+),([^,]+),([^,]+),([^,]+),")


def _ass_time(text: str) -> float:
    h, m, s = text.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def read_turns(ass_path: Path) -> list[dict]:
    """字幕の発話 (Main / Sub)。1 つの発話が続けて分かれたキューはつなぐ。"""
    cues = []
    for line in ass_path.read_text(encoding="utf-8").splitlines():
        m = _DIALOGUE.match(line)
        if not m:
            continue
        layer, start, end, style = m.groups()
        if style not in ("Main", "Sub") or layer != "1":
            continue
        cues.append((_ass_time(start), _ass_time(end), style))
    # L2 方式は 1 キューに複数の Dialogue (行ごと) があるので、同じ (start, end, style) は 1 つに
    cues = sorted(set(cues))
    turns: list[dict] = []
    for start, end, style in cues:
        if turns and turns[-1]["style"] == style and abs(turns[-1]["end"] - start) < 0.011:
            turns[-1]["end"] = end
        else:
            turns.append({"start": start, "end": end, "style": style})
    return turns


def decode_mono(path: Path):
    import numpy as np

    proc = subprocess.run(
        [find_ffmpeg(), "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(SR),
         "-f", "f32le", "-"],
        capture_output=True, check=True,
    )
    return np.frombuffer(proc.stdout, dtype="<f4")


def _frames_db(x, frame: int):
    import numpy as np

    n = len(x) // frame
    if n == 0:
        return np.array([])
    rms = np.sqrt(np.mean(x[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-20)
    return 20 * np.log10(rms)


def voice_edges(x, start_s: float, end_s: float, threshold_db: float = -50.0):
    """区間の中で声が始まる・終わる時刻 (秒)。声が無ければ None。"""
    import numpy as np

    frame = int(SR * 0.005)
    a, b = int(start_s * SR), int(end_s * SR)
    db = _frames_db(x[a:b], frame)
    loud = np.nonzero(db > threshold_db)[0]
    if len(loud) == 0:
        return None
    return start_s + loud[0] * frame / SR, start_s + (loud[-1] + 1) * frame / SR


def _pct(values, q):
    if not values:
        return None
    s = sorted(values)
    k = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return round(s[k], 3)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--voice", required=True)
    ap.add_argument("--ass", required=True)
    ap.add_argument("--json")
    ap.add_argument("--ref-voice", help="比べる元の combined_audio.wav (字幕と声のずれを発話ごとの相互相関で見る)")
    ap.add_argument("--ref-ass", help="比べる元の subtitles.ass")
    args = ap.parse_args()

    out: dict = {}
    final = measure_file(args.audio)
    final_samples = decode_mono(Path(args.audio))
    out["final"] = {
        "integrated_lufs": round(final.integrated_lufs, 2),
        "true_peak_dbtp": final.true_peak_dbtp,
        "duration_sec": round(len(final_samples) / SR, 3),
    }

    x = decode_mono(Path(args.voice))
    turns = read_turns(Path(args.ass))
    import numpy as np

    per_style: dict[str, list] = {"Main": [], "Sub": []}
    phrase_lufs: dict[str, list] = {"Main": [], "Sub": []}
    for t in turns:
        seg = x[int(t["start"] * SR): int(t["end"] * SR)]
        per_style[t["style"]].append(seg)
        if len(seg) >= int(0.4 * SR):
            m = measure_array(seg, SR, true_peak=False).integrated_lufs
            if np.isfinite(m):
                phrase_lufs[t["style"]].append(m)
    speakers = {}
    for style, segs in per_style.items():
        if not segs:
            continue
        m = measure_array(np.concatenate(segs), SR, true_peak=False).integrated_lufs
        vals = phrase_lufs[style]
        speakers[style] = {
            "integrated_lufs": round(m, 2),
            # 052 (lur_build.py の measure) と同じ母標準偏差 (np.std)
            "phrase_sd_lu": round(statistics.pstdev(vals), 2) if len(vals) > 1 else None,
            "phrases": len(segs),
        }
    out["speakers"] = speakers
    if "Main" in speakers and "Sub" in speakers:
        out["speaker_diff_lu_main_minus_sub"] = round(
            speakers["Main"]["integrated_lufs"] - speakers["Sub"]["integrated_lufs"], 2
        )

    edges = [voice_edges(x, t["start"], t["end"]) for t in turns]
    gaps: dict[str, list] = {"change": [], "same": [], "long": []}
    sync = []
    for i, t in enumerate(turns):
        if edges[i] is not None:
            sync.append((edges[i][0] - t["start"]) * 1000)
        if i + 1 < len(turns) and edges[i] is not None and edges[i + 1] is not None:
            g = edges[i + 1][0] - edges[i][1]
            if g > 1.5:  # 章の切れ目 (ジングル) とみなす
                gaps["long"].append(g)
            elif turns[i + 1]["style"] == t["style"]:
                gaps["same"].append(g)
            else:
                gaps["change"].append(g)
    out["gaps_sec"] = {
        k: {"n": len(v), "p10": _pct(v, 0.1), "median": _pct(v, 0.5), "p90": _pct(v, 0.9),
            "sum": round(sum(v), 2)}
        for k, v in gaps.items()
    }
    if sync:
        med = statistics.median(sync)
        out["subtitle_to_voice_onset_ms"] = {
            "median": round(med, 1),
            "max_dev_from_median": round(max(abs(s - med) for s in sync), 1),
            "n": len(sync),
        }

    if args.ref_voice and args.ref_ass:
        # 同じ発話の音を、字幕の頭を合わせて相互相関で比べる (チェーン・間の組み直しで声が字幕からずれていないか)
        ref = decode_mono(Path(args.ref_voice))
        ref_turns = read_turns(Path(args.ref_ass))
        lags = []
        if len(ref_turns) == len(turns):
            for t, r in zip(turns, ref_turns):
                n = int(min(t["end"] - t["start"], r["end"] - r["start"]) * SR)
                a = x[int(t["start"] * SR): int(t["start"] * SR) + n].astype(np.float64)
                b = ref[int(r["start"] * SR): int(r["start"] * SR) + n].astype(np.float64)
                if len(a) < SR // 10 or len(a) != len(b):
                    continue
                size = 1 << int(np.ceil(np.log2(2 * len(a))))
                c = np.fft.irfft(np.fft.rfft(a, size) * np.conj(np.fft.rfft(b, size)), size)
                max_lag = int(0.05 * SR)
                window = np.concatenate([c[-max_lag:], c[: max_lag + 1]])
                lags.append((int(np.argmax(window)) - max_lag) / SR * 1000)
        out["voice_vs_reference_lag_ms"] = {
            "n": len(lags),
            "max_abs": round(max(abs(v) for v in lags), 2) if lags else None,
            "median": round(statistics.median(lags), 2) if lags else None,
            "turns_match": len(ref_turns) == len(turns),
        }

    text = json.dumps(out, ensure_ascii=False, indent=2)
    print(text)
    if args.json:
        Path(args.json).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
