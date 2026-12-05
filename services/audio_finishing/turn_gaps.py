"""発話と発話の間を中身で決める (ブリーフ 030)

PM 決裁 2026-12-05 (field-restore 052 の聴き比べ):
- 話者が替わる所: 前のフレーズが問いかけ (末尾が ？ か ?)、または次のフレーズが相づち・反応で
  始まるなら quick_sec (0.30 秒)、ほかは normal_sec (0.50 秒)
- 同じ話者が続く所: same_speaker_sec (0.65 秒)
- 章の切れ目 (セグメントの最後の発話の後) は今までどおり pause_between_phrases_ms

秒数は「声の尻から次の声の頭」まで。VOICEVOX は発話の wav の前後に無音を付ける
(audio_query の prePhonemeLength / postPhonemeLength、既定 0.1 秒) ので、発話ごとに前後の無音を
測り、目標から差し引いた分だけ無音を挟む。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional, Sequence

from pydub import AudioSegment
from pydub.silence import detect_leading_silence

_CITATION_TAG = re.compile(r"\s*\[src=\d+\]")
# 末尾の問いかけの判定で読み飛ばす閉じ括弧・空白
_TRAILING_SKIP = " \t\r\n　」』）)】〕\"'”’"
# 書き出しの判定で読み飛ばす開き括弧・空白
_LEADING_SKIP = " \t\r\n　「『（(【〔\"'“‘"
# 1 文字の反応の語 (「あ」) の直後に来てよい文字
_ONE_CHAR_FOLLOW = "、。，．,.!！?？…‥ー〜~っッぁ 　」』"

KIND_QUICK = "quick"
KIND_NORMAL = "normal"
KIND_SAME = "same_speaker"
KIND_CHAPTER = "chapter"


def _clean(text: Optional[str]) -> str:
    return _CITATION_TAG.sub("", text or "")


def is_question(text: Optional[str]) -> bool:
    """末尾 (閉じ括弧・空白・引用タグを除く) が ？ か ? なら True。"""
    t = _clean(text).rstrip(_TRAILING_SKIP)
    return t.endswith("？") or t.endswith("?")


def starts_with_reaction(
    text: Optional[str],
    words: Sequence[str],
    exclude_prefixes: Sequence[str] = (),
) -> bool:
    """相づち・反応の語で始まるなら True。

    2 文字以上の語は先頭一致 (「なるほどね」「そうですね」「はいはい」も当たる)。
    1 文字の語 (「あ」) は、直後が区切り・小さい「っ」・長音か文の終わりのときだけ
    (「ありがとう」「あの」は当たらない)。exclude_prefixes で始まるものは当てない。
    """
    t = _clean(text).lstrip(_LEADING_SKIP)
    if not t:
        return False
    if any(t.startswith(p) for p in exclude_prefixes if p):
        return False
    for word in sorted((w for w in words if w), key=len, reverse=True):
        if not t.startswith(word):
            continue
        if len(word) >= 2:
            return True
        rest = t[len(word):]
        if rest == "" or rest[0] in _ONE_CHAR_FOLLOW:
            return True
    return False


def classify_gap(prev_text, prev_speaker, next_text, next_speaker, cfg) -> tuple[str, float]:
    """隣り合う 2 つの発話の間の種類と、声どうしの間 (秒)。"""
    if prev_speaker == next_speaker:
        return KIND_SAME, float(cfg.same_speaker_sec)
    if is_question(prev_text) or starts_with_reaction(
        next_text, cfg.reaction_words, getattr(cfg, "reaction_exclude_prefixes", ())
    ):
        return KIND_QUICK, float(cfg.quick_sec)
    return KIND_NORMAL, float(cfg.normal_sec)


def edge_silence_ms(audio: AudioSegment, cfg) -> tuple[int, int]:
    """発話の wav の頭と尻の無音 (ms)。片側 max_edge_silence_ms まで、合わせて長さまで。"""
    threshold = float(getattr(cfg, "edge_silence_threshold_dbfs", -50.0))
    chunk = max(1, int(getattr(cfg, "edge_silence_chunk_ms", 5)))
    cap = max(0, int(getattr(cfg, "max_edge_silence_ms", 400)))
    length = len(audio)
    if length <= 0:
        return 0, 0
    lead = detect_leading_silence(audio, silence_threshold=threshold, chunk_size=chunk)
    trail = detect_leading_silence(audio.reverse(), silence_threshold=threshold, chunk_size=chunk)
    lead = min(int(lead), cap, length)
    trail = min(int(trail), cap, max(0, length - lead))
    return lead, trail


@dataclass
class GapPlan:
    """phrase i と i+1 の間 (i = 0..n-2)。"""
    index: int
    kind: str
    target_ms: int          # 声の尻から次の声の頭までの目標
    trail_ms: int           # 前の発話の尻の無音
    lead_ms: int            # 次の発話の頭の無音
    inserted_ms: int        # 挟む無音

    @property
    def voice_gap_ms(self) -> int:
        return self.trail_ms + self.inserted_ms + self.lead_ms


def plan_turn_gaps(phrase_data: Sequence[tuple], cfg) -> list[GapPlan]:
    """phrase_data (audio, start, end, text, speaker) の隣どうしの間を決める。

    章の切れ目かどうかはここでは見ない (組み立て側が pause_between_phrases_ms に戻す)。
    """
    edges = [edge_silence_ms(item[0], cfg) for item in phrase_data]
    plans: list[GapPlan] = []
    for i in range(len(phrase_data) - 1):
        prev, nxt = phrase_data[i], phrase_data[i + 1]
        kind, target_sec = classify_gap(prev[3], prev[4], nxt[3], nxt[4], cfg)
        target_ms = int(round(target_sec * 1000))
        trail = edges[i][1]
        lead = edges[i + 1][0]
        inserted = max(0, target_ms - trail - lead)
        plans.append(GapPlan(i, kind, target_ms, trail, lead, inserted))
    return plans


def pad_to_whole_ms(audio: AudioSegment) -> AudioSegment:
    """尻に無音を足して、長さをちょうど整数 ms にする (時刻の積み上げと音の位置をずらさない)。

    24 / 48 kHz なら 1 ms = 24 / 48 frames なので、足すのは 1 ms 未満。
    """
    rate = int(audio.frame_rate)
    step = rate // math.gcd(rate, 1000)  # これの倍数の frames ならちょうど整数 ms
    frames = int(audio.frame_count())
    rem = frames % step
    if rem == 0:
        return audio
    pad_frames = step - rem
    pad = b"\x00" * (pad_frames * audio.sample_width * audio.channels)
    return audio._spawn(audio.raw_data + pad)


def exact_len_ms(audio: AudioSegment) -> int:
    return int(round(audio.frame_count() * 1000 / audio.frame_rate))


@dataclass
class LayoutItem:
    phrase_index: int
    start_ms: int
    end_ms: int
    silence_after_ms: int
    chapter_end: bool = False


def build_layout(
    durations_ms: Sequence[int],
    gaps_ms: Optional[Sequence[int]],
    segments: Optional[Sequence],
    segment_pauses: Optional[Sequence[tuple]],
    pause_ms: int,
) -> list[LayoutItem]:
    """発話の並べ方 (開始・終了 ms と、後ろに挟む無音)。冒頭 2 秒の無音は含まない。

    gaps_ms[i] は phrase i と i+1 の間に挟む無音 (None ならどこも pause_ms)。
    segments があるときは VoicevoxClient._combine_audio_with_pauses と同じ並べ方:
    セグメントの turn の数だけ発話を取り、セグメントの最後の発話の後は pause_ms
    (章の切れ目は変えない) + セグメントの後の間 (ジングル分)。
    segments が無いときは発話の間だけ (最後の発話の後は 0)。
    """
    n = len(durations_ms)

    def gap(i: int) -> int:
        if gaps_ms is None or i >= len(gaps_ms):
            return int(pause_ms)
        return int(gaps_ms[i])

    items: list[LayoutItem] = []
    t = 0
    if not segments:
        for i, d in enumerate(durations_ms):
            after = gap(i) if i < n - 1 else 0
            items.append(LayoutItem(i, t, t + int(d), after))
            t += int(d) + after
        return items

    idx = 0
    for seg_idx, segment in enumerate(segments):
        num_turns = len(getattr(segment, "turns", None) or [])
        seg_items: list[LayoutItem] = []
        for k in range(num_turns):
            if idx >= n:
                break
            last_in_seg = (k == num_turns - 1)
            after = int(pause_ms) if last_in_seg else gap(idx)
            item = LayoutItem(idx, t, t + int(durations_ms[idx]), after, chapter_end=last_in_seg)
            seg_items.append(item)
            items.append(item)
            t += int(durations_ms[idx]) + after
            idx += 1
        if segment_pauses and seg_idx < len(segment_pauses):
            pause_sec = segment_pauses[seg_idx][0]
            # 空のセグメントの後の間は _calculate_segment_pauses が 0 にするので、
            # 発話がまだ 1 つも無い所に間が来ることは無い (来ても前に挟む先が無いので数えない)
            if pause_sec and pause_sec > 0 and items:
                extra = int(pause_sec * 1000)
                items[-1].silence_after_ms += extra
                t += extra
    return items
