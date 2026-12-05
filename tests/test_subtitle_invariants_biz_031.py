"""実台本の字幕の不変条件を、Mac の本番の字体 (BIZ UDPGothic) で確かめる (ブリーフ 031)

test_subtitle_invariants_real_scripts.py は Meiryo (Windows) で測る形で、Meiryo の無い Mac では
描画幅のテストが skip になり、残りは概算幅 (estimate_width) で折り返す。Mac の本番は
ARG_FONT_DIR の BIZ UDPGothic で測るので (017)、同じ実台本をその字体で折り返して確かめる。

字体は test_render_fonts_017.py と同じく ARG_TEST_FONT_DIR か ~/radio-fonts から探し、
無ければ skip する。
"""
import json
import os
import re
from pathlib import Path

import pytest

from services import render_fonts as rf
from services.audio_synthesis import subtitle_layout as sl

REAL_SCRIPTS_DIR = Path(__file__).parent / "fixtures" / "real_scripts"
REAL_SCRIPTS = sorted(REAL_SCRIPTS_DIR.glob("*.json"))
MS_PER_CHAR = 130
_PUNCT_END = "、。，．！？!?,.」』）)】"


def _biz_regular():
    for candidate in (os.environ.get("ARG_TEST_FONT_DIR"), str(Path.home() / "radio-fonts")):
        if candidate and (Path(candidate) / rf.REGULAR_FILE_NAME).is_file():
            return Path(candidate) / rf.REGULAR_FILE_NAME
    return None


BIZ_REGULAR = _biz_regular()
pytestmark = pytest.mark.skipif(BIZ_REGULAR is None, reason="BIZ UDPGothic のある環境だけ")


@pytest.fixture(scope="module")
def measure():
    return sl.make_font_measurer(BIZ_REGULAR)


def _turn_texts(path: Path) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    script = data.get("script", data)
    return [turn["text"] for seg in script["segments"] for turn in seg["turns"]]


@pytest.fixture(scope="module", params=REAL_SCRIPTS, ids=lambda p: p.stem)
def laid_out(request, measure):
    out = []
    t = 2000
    for text in _turn_texts(request.param):
        end = t + max(1, len(text)) * MS_PER_CHAR
        out.append((text, sl.layout_turn(text, t, end, measure)))
        t = end + 500
    return out


def test_every_line_fits_safe_area(laid_out, measure):
    too_wide = [
        (round(measure(line)), line)
        for _, cues in laid_out
        for cue in cues
        for line in cue.lines
        if measure(line) > sl.MAX_TEXT_WIDTH_PX
    ]
    assert too_wide == []


def test_every_cue_within_line_cap(laid_out):
    assert [cue.lines for _, cues in laid_out for cue in cues if not 1 <= len(cue.lines) <= sl.MAX_LINES] == []


def test_no_character_lost(laid_out):
    squash = lambda s: re.sub(r"\s+", "", s)
    for text, cues in laid_out:
        assert squash("".join(c.text for c in cues)) == squash(sl.strip_for_display(text))


def test_no_line_starts_with_particle_or_bound_word(laid_out):
    bad = []
    for _, cues in laid_out:
        for cue in cues:
            for prev, line in zip(cue.lines, cue.lines[1:]):
                if prev[-1:] in _PUNCT_END:
                    continue
                if sl._starts_badly(line):
                    bad.append((prev, line))
    assert bad == []


def test_short_tail_after_comma_only_when_merge_is_impossible(laid_out, measure):
    bad = []
    for _, cues in laid_out:
        for prev, cue in zip(cues, cues[1:]):
            if prev.text.endswith(("、", "，", ",")) and len(re.sub(r"\s+", "", cue.text)) < sl.MIN_CUE_CHARS:
                if len(sl.wrap_lines(prev.text + cue.text, measure)) <= sl.MAX_LINES:
                    bad.append((prev.text, cue.text))
    assert bad == []
