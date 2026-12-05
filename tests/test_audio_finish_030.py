"""音の仕上げ (ブリーフ 030) のテスト

- 発話の間の規則 (問いかけ・反応・同じ話者・章の切れ目) と、VOICEVOX の前後の無音の差し引き
- 新しい間で字幕・チャプター・セグメントの時刻が音の位置どおりに積み上がること
- 既定 (切) では今までどおりであること
- 固定利得のミックスの組み立て
- 設定 (config.yaml の既定・Mac の overlay・master には fixed_gain が要る)
- iZotope の読み込みまわり (名前の合わせ方は偽のプラグインで。長さが変わらないことは
  pedalboard / プラグインが無い環境では skip)
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from pydub import AudioSegment
from pydub.generators import Sine

from core.models.config import (
    AudioMasterConfig,
    AudioMixConfig,
    TurnGapConfig,
    VideoRendererConfig,
    YamlConfig,
    deep_merge,
)
from core.models.curation import ScriptSegment
from core.models.script import DialogueTurn, Script
from services.audio_finishing.fixed_mix import (
    MixGains,
    build_fixed_mix_filter,
    ducking_multiplier,
    plan_gains,
)
from services.audio_finishing.loudness import parse_ebur128_summary
from services.audio_finishing.plugin_host import PluginError, resolve_param, set_params
from services.audio_finishing.turn_gaps import (
    KIND_NORMAL,
    KIND_QUICK,
    KIND_SAME,
    build_layout,
    classify_gap,
    exact_len_ms,
    is_question,
    pad_to_whole_ms,
    plan_turn_gaps,
    starts_with_reaction,
)
from services.audio_synthesis.voicevox_client import VoicevoxClient
from services.audio_synthesis.voicevox_segment_timing import calculate_segment_timings

ROOT = Path(__file__).resolve().parent.parent
SR = 24000
LEAD_MS = 100
TRAIL_MS = 100
PAUSE_MS = 500


def _phrase(voice_ms: int = 800, sr: int = SR, lead: int = LEAD_MS, trail: int = TRAIL_MS) -> AudioSegment:
    """VOICEVOX の発話の wav のまね: 前後に無音、真ん中に声 (正弦波)。"""
    tone = Sine(440, sample_rate=sr).to_audio_segment(duration=voice_ms, volume=-12.0)
    tone = tone.set_frame_rate(sr).set_sample_width(2).set_channels(1)
    return (
        AudioSegment.silent(duration=lead, frame_rate=sr)
        + tone
        + AudioSegment.silent(duration=trail, frame_rate=sr)
    )


def _cfg(**kw) -> TurnGapConfig:
    return TurnGapConfig(enabled=True, **kw)


# ---------------------------------------------------------------------------
# 規則
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "それって本当なのだ？", "どう思う?", "なぜでしょう？」", "本当に？ [src=3]", "えっ、そうなの？　",
])
def test_question_ends_with_question_mark(text):
    assert is_question(text)


@pytest.mark.parametrize("text", ["そうなのだ。", "？から始まる", "", None, "本当に！"])
def test_not_question(text):
    assert not is_question(text)


WORDS = TurnGapConfig().reaction_words
EXCLUDE = TurnGapConfig().reaction_exclude_prefixes


@pytest.mark.parametrize("text", [
    "うん、そうだね", "ええ、そのとおりです", "はい。", "なるほどなのだ", "そうですね", "へえ〜",
    "えっ、本当？", "あ、それ知ってる", "あっ、そうか", "あー、なるほど", "おお！", "たしかに。",
    "確かにそうね", "ちょっと待って、それは", "でも、それって", "いや、違うのだ", "「うん」",
])
def test_reaction_start(text):
    assert starts_with_reaction(text, WORDS, EXCLUDE)


@pytest.mark.parametrize("text", [
    "ありがとう", "あの件ですが", "あれは何", "そういえば、昨日", "そういう話なのだ", "今日はいい天気", "",
])
def test_not_reaction_start(text):
    assert not starts_with_reaction(text, WORDS, EXCLUDE)


def test_classify_gap_rules():
    cfg = _cfg()
    assert classify_gap("説明するのだ。", "A", "続きなのだ。", "A", cfg) == (KIND_SAME, 0.65)
    # 同じ話者なら問いかけでも 0.65
    assert classify_gap("どうなのだ？", "A", "うん。", "A", cfg) == (KIND_SAME, 0.65)
    assert classify_gap("どう思う？", "A", "難しいですね。", "B", cfg) == (KIND_QUICK, 0.30)
    assert classify_gap("説明するのだ。", "A", "なるほど。", "B", cfg) == (KIND_QUICK, 0.30)
    assert classify_gap("説明するのだ。", "A", "次の話題です。", "B", cfg) == (KIND_NORMAL, 0.50)


def test_reaction_words_are_configurable():
    cfg = _cfg(reaction_words=["ふむ"])
    assert classify_gap("説明。", "A", "ふむふむ", "B", cfg)[0] == KIND_QUICK
    assert classify_gap("説明。", "A", "うん", "B", cfg)[0] == KIND_NORMAL


# ---------------------------------------------------------------------------
# 前後の無音の差し引き
# ---------------------------------------------------------------------------
def test_plan_subtracts_voicevox_edge_silence():
    p = [_phrase() for _ in range(4)]
    data = [
        (p[0], 0, 0, "どう思う？", "A"),          # → B: 問いかけ 300
        (p[1], 0, 0, "難しいですね。", "B"),      # → B: 同じ話者 650
        (p[2], 0, 0, "考えてみます。", "B"),      # → A: ほか 500
        (p[3], 0, 0, "お願いするのだ。", "A"),
    ]
    plans = plan_turn_gaps(data, _cfg())
    assert [pl.kind for pl in plans] == [KIND_QUICK, KIND_SAME, KIND_NORMAL]
    for pl in plans:
        assert abs(pl.trail_ms - TRAIL_MS) <= 5
        assert abs(pl.lead_ms - LEAD_MS) <= 5
        # 声の尻から次の声の頭までが目標どおり
        assert pl.voice_gap_ms == pl.target_ms
    assert [pl.target_ms for pl in plans] == [300, 650, 500]
    assert abs(plans[0].inserted_ms - 100) <= 10
    assert abs(plans[1].inserted_ms - 450) <= 10
    assert abs(plans[2].inserted_ms - 300) <= 10


def test_inserted_gap_never_negative():
    p = [_phrase(lead=250, trail=250) for _ in range(2)]
    data = [(p[0], 0, 0, "どう？", "A"), (p[1], 0, 0, "うん", "B")]
    plans = plan_turn_gaps(data, _cfg())
    assert plans[0].inserted_ms == 0


def test_pad_to_whole_ms():
    odd = AudioSegment(data=b"\x01\x00" * 24013, sample_width=2, frame_rate=24000, channels=1)
    padded = pad_to_whole_ms(odd)
    assert padded.frame_count() % 24 == 0
    assert padded.frame_count() - odd.frame_count() < 24
    assert padded.raw_data[: len(odd.raw_data)] == odd.raw_data
    assert exact_len_ms(padded) * 24 == padded.frame_count()


# ---------------------------------------------------------------------------
# 組み立て: 章の切れ目・時刻の積み上げ
# ---------------------------------------------------------------------------
SEGMENT_SPECS = [
    # (segment_id, segment_type, 題, [(話者, 文)])
    ("intro", "intro", "はじめに", [("A", "始まるのだ。"), ("B", "よろしくお願いします。"), ("B", "今日は何の話？")]),
    ("deep_dive_1", "deep_dive", "HDD", [("A", "HDDの話なのだ。"), ("B", "なるほど。"), ("A", "続けるのだ。")]),
    ("conclusion", "conclusion", "まとめ", [("B", "まとめます。"), ("A", "ありがとうなのだ。")]),
]
JINGLE_SEC = 3.0
PRE_JINGLE_SEC = 0.5


def _build_case():
    segments, turns, phrase_data = [], [], []
    for seg_id, seg_type, title, lines in SEGMENT_SPECS:
        seg_turns = [{"speaker": sp, "text": tx, "section": seg_type if n == 0 else None}
                     for n, (sp, tx) in enumerate(lines)]
        segments.append(ScriptSegment(
            segment_id=seg_id, segment_type=seg_type,  # type: ignore[arg-type]
            topic_title=title, turns=seg_turns, context_summary="",
        ))
        for n, (sp, tx) in enumerate(lines):
            turns.append(DialogueTurn(speaker=sp, text=tx, section=seg_type if n == 0 else None,
                                      chapter_title=title if n == 0 else None))
            phrase_data.append((_phrase(600 + 37 * len(phrase_data)), 0, 0, tx, sp))
    # Script は 10 ターン以上を求めるので、検査を通さずに作る (時刻の積み上げだけを見る)
    script = Script.model_construct(title="t", thumbnail_title="t", sections=turns)
    segment_pauses = [
        (PRE_JINGLE_SEC + JINGLE_SEC, Path("jingle.wav"), JINGLE_SEC) if i < len(segments) - 1 else (0.0, None, None)
        for i in range(len(segments))
    ]
    return script, segments, phrase_data, segment_pauses


def _client_with(turn_cfg: TurnGapConfig | None):
    client = VoicevoxClient.__new__(VoicevoxClient)
    if turn_cfg is not None:
        from types import SimpleNamespace
        client.audio_config = SimpleNamespace(turn_gaps=turn_cfg, voice_chain=None)
    return client


def _combine(tmp_path, turn_cfg=None):
    script, segments, phrase_data, segment_pauses = _build_case()
    client = _client_with(turn_cfg)
    phrase_data, gaps = client._finish_phrases(phrase_data, PAUSE_MS, segment_pauses, segments, tmp_path)
    if gaps is None:
        combined, adjusted = client._combine_audio_with_pauses(phrase_data, PAUSE_MS, segment_pauses, segments)
    else:
        combined, adjusted = client._combine_audio_with_pauses(
            phrase_data, PAUSE_MS, segment_pauses, segments, gaps_ms=gaps
        )
    return client, script, segments, segment_pauses, phrase_data, gaps, combined, adjusted


def test_disabled_is_unchanged(tmp_path):
    script, segments, phrase_data, segment_pauses = _build_case()
    client = VoicevoxClient.__new__(VoicevoxClient)  # audio_config なし (既存テストと同じ作り)
    out, gaps = client._finish_phrases(phrase_data, PAUSE_MS, segment_pauses, segments, tmp_path)
    assert gaps is None and out is phrase_data
    off = _client_with(TurnGapConfig(enabled=False))
    out, gaps = off._finish_phrases(phrase_data, PAUSE_MS, segment_pauses, segments, tmp_path)
    assert gaps is None and out is phrase_data
    assert not (tmp_path / "turn_gaps_report.json").exists()


def test_gaps_inside_segments_and_chapter_boundaries(tmp_path):
    *_, gaps, combined, adjusted = _combine(tmp_path, _cfg())
    starts = [a[1] for a in adjusted]
    ends = [a[2] for a in adjusted]
    between = [starts[i + 1] - ends[i] for i in range(len(adjusted) - 1)]
    jingle_ms = int((PRE_JINGLE_SEC + JINGLE_SEC) * 1000)
    # 0: A→B 普通 500-200=300 / 1: B→B 同じ 650-200=450 / 2: 章の切れ目 = 500 + ジングル
    # 3: A→B 反応 300-200=100 / 4: B→A 普通 300 / 5: 章の切れ目 / 6: B→A 普通 300
    expected = [300, 450, PAUSE_MS + jingle_ms, 100, 300, PAUSE_MS + jingle_ms, 300]
    for got, want in zip(between, expected):
        assert abs(got - want) <= 10, (between, expected)
    assert (tmp_path / "turn_gaps_report.json").exists()


def test_timestamps_match_audio_position(tmp_path):
    *_, combined, adjusted = _combine(tmp_path, _cfg())
    sw, fr = combined.sample_width, combined.frame_rate
    raw = combined.raw_data
    for audio, start_ms, end_ms, _, _ in adjusted:
        a = start_ms * fr // 1000 * sw
        assert raw[a:a + len(audio.raw_data)] == audio.raw_data
        assert end_ms - start_ms == exact_len_ms(audio)
    # 最後の発話の後は pause_ms (今までどおり)
    assert exact_len_ms(combined) == adjusted[-1][2] + PAUSE_MS


def test_shorter_than_fixed_pause(tmp_path):
    *_, combined_new, _ = _combine(tmp_path, _cfg())
    *_, combined_old, _ = _combine(tmp_path, None)
    # 章の切れ目以外の 5 か所が 500 → 300/450/100/300/300 になる (合計 1050 ms 短い。
    # 今の作りの無音は 11025 Hz で作って合わせるので数 ms の端数が出る)
    diff = len(combined_old) - len(combined_new)
    assert 1040 <= diff <= 1060


def test_subtitles_chapters_and_segment_timings_follow_new_gaps(tmp_path, monkeypatch):
    client, script, segments, segment_pauses, _, _, combined, adjusted = _combine(tmp_path, _cfg())
    # 字幕: 各発話の最初のキューが発話の頭 (冒頭 2 秒の無音を足した時刻) に来る
    ass = tmp_path / "subtitles.ass"
    client._generate_ass(adjusted, ass)
    starts_in_ass = set(re.findall(r"^Dialogue: 1,([^,]+),", ass.read_text(encoding="utf-8"), re.M))
    for _, start_ms, _, _, _ in adjusted:
        assert VoicevoxClient._ms_to_ass_time(start_ms + 2000) in starts_in_ass

    # チャプター: 各セグメントの最初の発話の頭
    chapters = client._build_chapters(adjusted, script, segments=segments)
    first_idx = [0, 3, 6]
    assert [c.start_time_sec for c in chapters] == [(adjusted[i][1] + 2000) / 1000 for i in first_idx]
    assert [c.title for c in chapters] == ["はじめに", "HDD", "まとめ"]

    # セグメントの時刻 (背景の切り替え・章タイトルに使う)
    timings = calculate_segment_timings(script, segments, adjusted, segment_pauses)
    assert [t.start_sec for t in timings] == [(adjusted[i][1] + 2000) / 1000 for i in first_idx]
    flat_turn_starts = [s for t in timings for s in t.turn_start_secs]
    assert flat_turn_starts == [(a[1] + 2000) / 1000 for a in adjusted]
    # 最後のセグメントの終わり = 音の長さ (冒頭 2 秒 + 組み立て + 末尾 5 秒) から最後の pause を除いた所
    assert timings[-1].end_sec == pytest.approx((adjusted[-1][2] + 2000 + 5000) / 1000)


def test_build_layout_without_segments():
    items = build_layout([1000, 800, 600], [120, 340], None, None, PAUSE_MS)
    assert [(i.start_ms, i.end_ms, i.silence_after_ms) for i in items] == [
        (0, 1000, 120), (1120, 1920, 340), (2260, 2860, 0),
    ]


def test_build_layout_default_gap_matches_old_combine(tmp_path):
    """gaps_ms=None の並べ方は今の _combine_audio_with_pauses の時刻と同じ。"""
    script, segments, phrase_data, segment_pauses = _build_case()
    padded = [(pad_to_whole_ms(p[0]),) + p[1:] for p in phrase_data]
    durations = [exact_len_ms(p[0]) for p in padded]
    t, old = 0, []
    for p, d in zip(padded, durations):
        old.append((p[0], t, t + d, p[3], p[4]))
        t += d + PAUSE_MS
    client = VoicevoxClient.__new__(VoicevoxClient)
    _, adjusted = client._combine_audio_with_pauses(old, PAUSE_MS, segment_pauses, segments)
    layout = build_layout(durations, None, segments, segment_pauses, PAUSE_MS)
    assert [(i.start_ms, i.end_ms) for i in layout] == [(a[1], a[2]) for a in adjusted]


# ---------------------------------------------------------------------------
# 固定利得のミックス
# ---------------------------------------------------------------------------
def test_plan_gains():
    g = plan_gains(-20.0, -12.0, [-10.0, -16.0], AudioMixConfig(mode="fixed_gain"))
    assert g.bgm_gain_db == pytest.approx(-20.0 - 14.29 + 12.0)
    assert g.jingle_gain_db == pytest.approx([-23.0 + 10.0, -23.0 + 16.0])


def test_ducking_multiplier_matches_current_rule():
    assert ducking_multiplier(0.05, 0.04) == pytest.approx(0.8)
    assert ducking_multiplier(0.15, 0.04) == pytest.approx(0.04 / 0.15)
    assert ducking_multiplier(0.05, 0.08) == pytest.approx(0.25)


def test_fixed_mix_filter_has_no_auto_division():
    gains = MixGains(voice_lufs=-20.0, bgm_lufs=-12.0, bgm_gain_db=-6.0206, jingle_lufs=[-10.0], jingle_gain_db=[0.0])
    f = build_fixed_mix_filter(gains, [61500], 900.0, 3.0, 3.0, jingle_periods=[(61.5, 64.5)],
                               duck_multiplier=0.8, finish="none")
    assert "normalize=0" in f
    assert "amix=inputs=3:duration=first" in f
    assert "[1:a]volume=0.500000" in f
    assert "volume=0.800000:enable='between(t,61.5,64.5)'" in f
    assert "afade=t=out:st=897.0:d=3.0" in f
    assert "[2:a]adelay=delays=61500|61500,volume=1.000000[jingle0]" in f
    assert "loudnorm" not in f
    assert f.endswith("[mixed]anull[aout]")
    f2 = build_fixed_mix_filter(gains, [], 900.0, 3.0, 3.0, finish="loudnorm")
    assert f2.endswith("[mixed]loudnorm=I=-14:TP=-1:LRA=11[aout]")
    assert "amix=inputs=2:" in f2 and "enable=" not in f2


def test_renderer_fixed_gain_command(tmp_path):
    from core.models import SegmentTimelineEntry, VideoTimeline
    from services.video_rendering.audio_track_renderer import AudioTrackRenderer

    r = AudioTrackRenderer.__new__(AudioTrackRenderer)
    r.ffmpeg_path = "ffmpeg"
    r.enable_ducking = True
    r.ducking_level = 0.04

    def seg(i, jingle):
        return SegmentTimelineEntry(
            segment_id=f"s{i}", segment_type="deep_dive", topic_title=None,
            audio_start_sec=0, audio_end_sec=10, duration_sec=10, video_duration_sec=10,
            video_cut_time_sec=10, background_image_path=Path("x.png"),
            jingle_path=Path(f"j{i}.wav") if jingle else None,
            jingle_start_sec=10.5 + i if jingle else None, jingle_duration_sec=3.0 if jingle else None,
        )

    tl = VideoTimeline(segments=[seg(0, True), seg(1, True), seg(2, False)], total_duration_sec=100.0,
                       main_audio_path=Path("voice.wav"), bgm_path=Path("bgm.mp3"), bgm_volume=0.05,
                       fade_in_sec=3.0, fade_out_sec=3.0)
    gains = MixGains(-20.0, -12.0, -22.29, [-10.0, -11.0], [-13.0, -12.0])
    cmd = r._build_fixed_gain_command(tl, tmp_path / "pre.f32", gains, finish="none")
    assert cmd[cmd.index("-filter_complex") + 1].count("[jingle") == 4  # 2 本 × (出力 + amix の入力)
    assert cmd[-7:] == ["-f", "f32le", "-ar", "48000", "-ac", "2", str(tmp_path / "pre.f32")]
    assert "volume=0.800000:enable=" in cmd[cmd.index("-filter_complex") + 1]
    cmd2 = r._build_fixed_gain_command(tl, tmp_path / "out.wav", gains, finish="loudnorm")
    assert "pcm_s16le" in cmd2 and "loudnorm" in cmd2[cmd2.index("-filter_complex") + 1]


def test_parse_ebur128_summary():
    stderr = """
[Parsed_ebur128_0 @ 0x1] t: 1.0  TARGET:-23 LUFS    M: -20.0 S:-120.7     I: -19.0 LUFS
[Parsed_ebur128_0 @ 0x1] Summary:

  Integrated loudness:
    I:         -14.02 LUFS
    Threshold: -24.3 LUFS

  Loudness range:
    LRA:         5.1 LU
    Threshold: -34.4 LUFS
    LRA low:   -18.2 LUFS
    LRA high:  -13.1 LUFS

  True peak:
    Peak:       -1.04 dBFS
"""
    m = parse_ebur128_summary(stderr)
    assert m.integrated_lufs == pytest.approx(-14.02)
    assert m.true_peak_dbtp == pytest.approx(-1.04)
    assert m.lra_lu == pytest.approx(5.1)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg が無い")
def test_measure_array_with_ffmpeg(tmp_path):
    import numpy as np

    from services.audio_finishing.loudness import measure_array

    t = np.arange(48000 * 3) / 48000
    x = (0.1 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
    m = measure_array(x, 48000, work_dir=tmp_path)
    # 1 kHz・-20 dBFS の正弦波 (モノラル) はおよそ -23 LUFS
    assert -24.5 < m.integrated_lufs < -21.5


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
def _base_yaml() -> dict:
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


def test_config_defaults_keep_current_behaviour():
    cfg = YamlConfig.model_validate(_base_yaml())
    assert cfg.audio_synthesizer.turn_gaps.enabled is False
    assert cfg.audio_synthesizer.voice_chain.enabled is False
    assert cfg.video_renderer.mix.mode == "amix"
    assert cfg.video_renderer.master.enabled is False
    assert cfg.audio_synthesizer.pause_between_phrases_ms == 500


def test_mac_overlay_turns_everything_on():
    overlay = yaml.safe_load((ROOT / "config" / "mac_audio.overlay.yaml").read_text(encoding="utf-8"))
    cfg = YamlConfig.model_validate(deep_merge(_base_yaml(), overlay))
    a = cfg.audio_synthesizer
    assert a.turn_gaps.enabled and (a.turn_gaps.quick_sec, a.turn_gaps.normal_sec, a.turn_gaps.same_speaker_sec) == (0.30, 0.50, 0.65)
    assert a.voice_chain.enabled and set(a.voice_chain.chains) == {"main", "sub"}
    assert [s.plugin for s in a.voice_chain.chains["main"]] == [
        "Nectar 5 Equalizer", "Nectar 5 Vocal Stabilizer", "Nectar 5 DeEsser", "Neutron 5 Compressor",
    ]
    # DeEsser は wet mix 50%(100% にしない)
    for role in ("main", "sub"):
        deesser = a.voice_chain.chains[role][2]
        assert deesser.params["deesser_wet_mix"] == 50.0
    assert a.voice_chain.chains["main"][3].params["c1_b1_threshold"] == -20.88
    assert a.voice_chain.chains["sub"][3].params["c1_b1_threshold"] == -17.36
    v = cfg.video_renderer
    assert v.mix.mode == "fixed_gain" and v.master.enabled
    assert v.master.premaster_lufs == -15.0
    dyn_eq, maximizer = v.master.chain
    assert dyn_eq.params["dyneq_stereo_main_dyn_trigger_mode_1"] is False
    assert maximizer.params[v.master.maximizer_input_gain_param] == 2.5
    assert maximizer.params[v.master.maximizer_ceiling_param] == -1.3
    # overlay の他の値は config.yaml のまま
    assert a.pause_between_phrases_ms == 500
    assert v.bgm_volume == 0.15


def test_multiple_overlays_stack_in_order(monkeypatch, tmp_path):
    from core.models.config import load_config, resolve_config_overlays

    monkeypatch.delenv("ARG_CONFIG", raising=False)
    both = "config/b70.overlay.yaml,config/mac_audio.overlay.yaml"
    for spec in (both, ["config/b70.overlay.yaml", "config/mac_audio.overlay.yaml"]):
        cfg = load_config(ROOT, overlay=spec)
        assert cfg.yaml.image_provider == "comfyui"            # b70
        assert cfg.yaml.audio_synthesizer.voice_chain.enabled   # mac_audio
    # 後ろが勝つ
    later = tmp_path / "later.yaml"
    later.write_text("video_renderer:\n  mix:\n    mode: amix\n  master:\n    enabled: false\n", encoding="utf-8")
    cfg = load_config(ROOT, overlay=["config/mac_audio.overlay.yaml", str(later)])
    assert cfg.yaml.video_renderer.mix.mode == "amix"
    assert cfg.yaml.audio_synthesizer.turn_gaps.enabled
    # 環境変数でもカンマ区切りが使える。1 つなら今までどおり
    monkeypatch.setenv("ARG_CONFIG", both)
    assert [p.name for p in resolve_config_overlays(ROOT)] == ["b70.overlay.yaml", "mac_audio.overlay.yaml"]
    monkeypatch.setenv("ARG_CONFIG", "config/b70.overlay.yaml")
    assert [p.name for p in resolve_config_overlays(ROOT)] == ["b70.overlay.yaml"]
    # どれか 1 つでも無ければ止まる
    with pytest.raises(FileNotFoundError):
        load_config(ROOT, overlay="config/b70.overlay.yaml,config/nope.yaml")


def test_master_requires_fixed_gain_mix():
    with pytest.raises(ValueError):
        VideoRendererConfig(master=AudioMasterConfig(enabled=True))
    VideoRendererConfig(master=AudioMasterConfig(enabled=True), mix=AudioMixConfig(mode="fixed_gain"))
    with pytest.raises(ValueError):
        AudioMixConfig(mode="loud")


def test_pedalboard_is_mac_only_requirement():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    line = next(l for l in text.splitlines() if l.startswith("pedalboard"))
    assert 'sys_platform == "darwin"' in line


def test_finishing_modules_do_not_import_pedalboard():
    code = (
        "import sys; sys.modules['pedalboard'] = None\n"  # import されたら ImportError になる
        "import services.audio_finishing.turn_gaps, services.audio_finishing.loudness\n"
        "import services.audio_finishing.fixed_mix, services.audio_finishing.plugin_host\n"
        "import services.audio_finishing.voice_chain, services.audio_finishing.mastering\n"
        "import services.audio_synthesis.voicevox_client, services.video_rendering.audio_track_renderer\n"
        "print('ok')\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "ok" in proc.stdout


# ---------------------------------------------------------------------------
# プラグインのパラメータの名前合わせ (偽のプラグイン)
# ---------------------------------------------------------------------------
class _Param:
    def __init__(self, name):
        self.name = name


class _FakePlugin:
    def __init__(self, snap=None):
        self.__dict__["parameters"] = {
            "b1_frequency_hz": _Param("B1 Frequency"),
            "c1_b1_threshold_db": _Param("C1 B1 Threshold"),
            "mode": _Param("Mode"),
            "soft_clip": _Param("Soft Clip"),
        }
        self.__dict__["_snap"] = snap or {}

    def __setattr__(self, key, value):
        if key not in self.parameters:
            raise AttributeError(key)
        self.__dict__[key] = self._snap.get(key, lambda v: v)(value)


def test_param_names_match_with_units_and_separators():
    p = _FakePlugin()
    assert resolve_param(p, "b1_frequency") == "b1_frequency_hz"
    assert resolve_param(p, "B1 Frequency") == "b1_frequency_hz"
    assert resolve_param(p, "c1_b1_threshold") == "c1_b1_threshold_db"
    applied = set_params(p, {"b1_frequency": 79.92, "mode": "Cut", "soft_clip": False}, "fake")
    assert applied["b1_frequency"]["attr"] == "b1_frequency_hz"
    assert p.b1_frequency_hz == 79.92 and p.mode == "Cut" and p.soft_clip is False


def test_unknown_param_stops_with_suggestion():
    with pytest.raises(PluginError, match="b1_frequency_hz"):
        set_params(_FakePlugin(), {"b1_freq": 80.0}, "fake")


def test_readback_mismatch_stops_when_strict():
    p = _FakePlugin(snap={"c1_b1_threshold_db": lambda v: v + 3.0})
    with pytest.raises(PluginError, match="になった"):
        set_params(p, {"c1_b1_threshold": -20.88}, "fake", strict=True)
    set_params(_FakePlugin(snap={"c1_b1_threshold_db": lambda v: v + 3.0}),
               {"c1_b1_threshold": -20.88}, "fake", strict=False)


def test_voice_chain_without_pedalboard_stops(monkeypatch, tmp_path):
    """入なのに pedalboard が無いときは、今の作りに戻さず止める。"""
    from core.models.config import PluginStageConfig, VoiceChainConfig
    from services.audio_finishing import plugin_host

    def boom():
        raise PluginError("pedalboard を import できない")

    monkeypatch.setattr(plugin_host, "import_pedalboard", boom)
    from services.audio_finishing import voice_chain

    monkeypatch.setattr(voice_chain, "measure_array",
                        lambda *a, **k: type("L", (), {"integrated_lufs": -25.0})())
    cfg = VoiceChainConfig(enabled=True, sample_rate=SR,
                           chains={"main": [PluginStageConfig(plugin="X")], "sub": [PluginStageConfig(plugin="X")]})
    data = [(_phrase(), 0, 0, "a", "A"), (_phrase(), 0, 0, "b", "B")]
    with pytest.raises(PluginError):
        voice_chain.apply_voice_chain(data, [0, 1500], cfg, work_dir=tmp_path)


# ---------------------------------------------------------------------------
# チェーンで長さが変わらない (pedalboard が無い環境では skip)
# ---------------------------------------------------------------------------
def test_process_aligned_keeps_length_and_position():
    pb = pytest.importorskip("pedalboard")
    import numpy as np

    from services.audio_finishing.plugin_host import measure_latency, process_aligned

    board = pb.Pedalboard([pb.HighpassFilter(cutoff_frequency_hz=80.0), pb.Gain(gain_db=-3.0)])
    n = 48000 * 2 + 123
    x = np.zeros((2, n), np.float32)
    x[:, 30000] = 0.5
    lag = measure_latency(board, 48000, 2)
    y = process_aligned(board, x, 48000, lag=lag)
    assert y.shape == x.shape
    assert int(np.argmax(np.abs(y[0]))) == 30000


def test_residual_lag_finds_known_delay():
    import numpy as np

    from services.audio_finishing.plugin_host import residual_lag, shift_back

    rng = np.random.default_rng(0)
    x = rng.standard_normal(48000 * 30).astype(np.float32) * 0.1
    for delay in (0, 430, -200):
        y = np.roll(x, delay)
        assert residual_lag(x, y, 48000) == delay
        if delay > 0:
            back = shift_back(y, delay)
            assert np.array_equal(back[: len(x) - delay], x[: len(x) - delay])


def test_phrase_smoothing_halves_the_spread(monkeypatch):
    import numpy as np

    from core.models.config import VoiceChainConfig
    from services.audio_finishing import voice_chain

    levels = {0: -20.0, 1: -24.0, 2: -26.0}  # 平均 -23.333

    class _L:
        def __init__(self, v):
            self.integrated_lufs = v

    samples = [np.full(48000, float(i + 1), np.float32) for i in range(3)]
    calls = iter([levels[0], levels[1], levels[2]])
    monkeypatch.setattr(voice_chain, "measure_array", lambda *a, **k: _L(next(calls)))
    cfg = VoiceChainConfig(phrase_smooth={"main": 0.5}, phrase_smooth_max_db=2.0)
    rows = voice_chain._smooth_phrases(samples, [0, 1, 2], 48000, cfg, "main", None, None)
    gains = [r["gain_db"] for r in rows]
    assert gains == pytest.approx([-1.67, 0.33, 1.33], abs=0.01)
    assert samples[0][0] == pytest.approx(1.0 * 10 ** (-1.6667 / 20), rel=1e-3)
    # 役に指定が無ければ触らない
    assert voice_chain._smooth_phrases(samples, [0], 48000, cfg, "sub", None, None) == []
    # ±2 dB で頭打ち
    calls2 = iter([-10.0, -30.0])
    monkeypatch.setattr(voice_chain, "measure_array", lambda *a, **k: _L(next(calls2)))
    rows = voice_chain._smooth_phrases([np.ones(48000, np.float32)] * 2, [0, 1], 48000, cfg, "main", None, None)
    assert [r["gain_db"] for r in rows] == [-2.0, 2.0]


def _izotope_ready() -> bool:
    try:
        import pedalboard  # noqa: F401
    except Exception:
        return False
    return Path("/Library/Audio/Plug-Ins/VST3").is_dir() and shutil.which("ffmpeg") is not None


@pytest.mark.skipif(not _izotope_ready(), reason="pedalboard / VST3 / ffmpeg が無い (Mac だけで流す)")
def test_izotope_voice_chain_keeps_phrase_lengths(tmp_path):
    from core.models.config import VoiceChainConfig
    from services.audio_finishing.voice_chain import apply_voice_chain

    overlay = yaml.safe_load((ROOT / "config" / "mac_audio.overlay.yaml").read_text(encoding="utf-8"))
    cfg = VoiceChainConfig.model_validate(overlay["audio_synthesizer"]["voice_chain"])
    try:
        from services.audio_finishing.plugin_host import resolve_plugin_path
        for stages in cfg.chains.values():
            for s in stages:
                resolve_plugin_path(s.plugin, cfg.plugin_dir)
    except PluginError as e:
        pytest.skip(f"iZotope のプラグインが無い: {e}")

    sr = cfg.sample_rate
    data = []
    t = 0
    starts = []
    for i in range(6):
        p = _phrase(900 + 50 * i, sr=sr)
        data.append((p, 0, 0, f"文{i}", "AB"[i % 2]))
        starts.append(t)
        t += len(p) + 400
    out, report = apply_voice_chain(data, starts, cfg, work_dir=tmp_path)
    assert [o[0].frame_count() for o in out] == [d[0].frame_count() for d in data]
    assert set(report["roles"]) == {"main", "sub"}
