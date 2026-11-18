"""場面画像・サムネイル背景にメーカーのロゴが出やすい問題を弱めるテスト (029)

- radio_director 086 (パスキー回) の導入の場面 (スマホとノートパソコン) で、候補 9 枚中 8 枚にリンゴのロゴが出た
- 固定の前置きにロゴを名指しで禁じる語を足す (場面画像・サムネイル背景は同じ前置き)
- LLM が返す場面プロンプトにブランド名・ロゴの語があれば 1 回やり直し、直らなければ一般名に置き換える
- 画像は作らない (LLM は Mock)
"""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from services.script_generation.image_prompt_generator import ImagePromptGenerator
from tests.test_scene_prompt_fallback import GOOD_BODY, SHORT_SENTENCE, _long_body, _response, _scene
from tests.test_scene_visuals import FACTORY_PATH, _make_generator
from tests.test_thumbnail_scene_prompt_024 import REPLY_080, _run
from tests.test_thumbnail_scene_prompt_024 import _make_generator as _make_thumb_generator

LOGO_CLAUSE = "no logos, brand marks or emblems"
BLANK_CLAUSE = "plain matte unbranded device surfaces with blank lids and backs"

# 086 の導入の場面で出そうな返答 (ブランド名入り)
BRAND_BODY = (
    "An Apple MacBook Pro and an iPhone 15 lying on a light oak desk toward the middle of the room, "
    "filling about half of the frame, a glowing apple logo on the lid, soft teal glow, "
    "shot on Kodak Portra 400 film"
)
GENERIC_BODY = (
    "A slim aluminium laptop and a smartphone lying on a light oak desk toward the middle of the room, "
    "filling about half of the frame, soft teal glow, shot on Kodak Portra 400 film"
)
PASSKEY_DRAW = "部屋の中央寄りの机の上に、閉じたノートパソコン1台とスマホ1台"


def _passkey_scene(**kw):
    return _scene(segment_id="intro_scene1", draw=PASSKEY_DRAW, avoid=(), **kw)


def _no_visual_scene():
    return _passkey_scene().model_copy(update={"scene_visual": None})


# ---------------------------------------------------------------- 前置き

def test_prefix_names_logos_and_keeps_its_shape():
    prefix = ImagePromptGenerator.SEGMENT_PROMPT_PREFIX
    assert prefix.startswith(
        "An unpopulated, wordless scene with no people, no hands, no faces, no text, signage or labels, "
    )
    assert LOGO_CLAUSE in prefix
    assert BLANK_CLAUSE in prefix
    assert prefix.endswith(": ")
    # ブランド名そのものは前置きに書かない (名指しすると呼び込む)
    assert "apple" not in prefix.lower()
    assert ImagePromptGenerator._find_brand_word(prefix.replace(LOGO_CLAUSE, "")) is None


@patch(FACTORY_PATH)
def test_scene_prompt_is_prefix_plus_body(mock_factory_create):
    """既存の場面の形 (前置き + LLM の本文) は変わらない。"""
    gen, port = _make_generator(mock_factory_create, GENERIC_BODY)
    prompt = asyncio.run(gen.generate_prompt(_passkey_scene()))
    assert prompt == gen.SEGMENT_PROMPT_PREFIX + GENERIC_BODY
    assert LOGO_CLAUSE in prompt
    assert port.generate.await_count == 1
    assert gen.warnings == []


@patch(FACTORY_PATH)
def test_fallback_and_short_prompts_carry_logo_clause(mock_factory_create):
    gen, port = _make_generator(mock_factory_create)
    for segment_type in ("intro", "deep_dive", "conclusion"):
        seg = _scene().model_copy(update={"segment_type": segment_type, "scene_visual": None})
        assert gen._get_fallback_prompt(seg).startswith(gen.SEGMENT_PROMPT_PREFIX)
    port.generate = AsyncMock(side_effect=[
        _response(_long_body()), _response(_long_body(300)), _response(SHORT_SENTENCE),
    ])
    short = asyncio.run(gen.generate_prompt(_scene()))
    assert short.startswith(gen.SEGMENT_PROMPT_PREFIX + SHORT_SENTENCE.rstrip("."))
    assert len(short) <= gen.MAX_SEGMENT_PROMPT_CHARS


@patch(FACTORY_PATH)
def test_thumbnail_scene_prompt_carries_logo_clause(mock_factory_create):
    gen, _ = _make_thumb_generator(mock_factory_create, REPLY_080)
    prompt = _run(gen)
    assert prompt.startswith(ImagePromptGenerator.SEGMENT_PROMPT_PREFIX)
    assert LOGO_CLAUSE in prompt and BLANK_CLAUSE in prompt
    assert "In the right third of the frame, toward the right edge:" in prompt
    assert len(prompt) <= ImagePromptGenerator.MAX_SEGMENT_PROMPT_CHARS


def test_longest_thumbnail_parts_still_fit():
    gen = ImagePromptGenerator.__new__(ImagePromptGenerator)
    fixed = len(gen._compose_thumbnail_prompt("", "", ""))
    assert fixed + 3 * 80 <= ImagePromptGenerator.MAX_SEGMENT_PROMPT_CHARS


# ---------------------------------------------------------------- 拒否語

@pytest.mark.parametrize("text,word", [
    ("an Apple laptop on a desk", "Apple"),
    ("an apple laptop on a desk", "apple"),
    ("a silver MacBook Air", "MacBook"),
    ("an iPhone lying face down", "iPhone"),
    ("an iPad on a stand", "iPad"),
    ("a Samsung phone", "Samsung"),
    ("a Galaxy smartphone", "Galaxy"),
    ("a Google Pixel phone", "Google"),
    ("a pixel phone on a table", "pixel"),
    ("a laptop with a glowing logo on the lid", "logo"),
    ("a phone with a small emblem", "emblem"),
    ("a branded laptop sleeve", "branded"),
    ("a laptop whose brand name is hidden", "brand name"),
])
def test_brand_and_logo_words_are_found(text, word):
    assert ImagePromptGenerator._find_brand_word(text) == word


@pytest.mark.parametrize("text", [
    GOOD_BODY,
    GENERIC_BODY,
    "a bowl of red apples on a kitchen table",
    "an apple and a knife on a cutting board",
    "a pixel grid of tiles on the wall",
    "a galaxy of stars over a dark sea",
    "plain matte unbranded device surfaces",
    "a smartphone lying face down beside a laptop",
])
def test_ordinary_words_are_not_brands(text):
    assert ImagePromptGenerator._find_brand_word(text) is None


@pytest.mark.parametrize("text,expected", [
    ("An Apple MacBook Pro on a desk", "A laptop on a desk"),
    ("an iPhone 15 Pro and an iPad Air on a shelf", "a smartphone and a tablet on a shelf"),
    ("a Samsung Galaxy S24 phone on a desk", "a phone on a desk"),
    ("a Google Pixel 8 phone", "a phone"),
    ("an Apple laptop on a desk", "a laptop on a desk"),
    ("a Sony OLED television on a stand", "an OLED television on a stand"),
    ("a laptop on a desk, a glowing apple logo on the lid, soft teal glow",
     "a laptop on a desk, soft teal glow"),
])
def test_strip_brands(text, expected):
    stripped = ImagePromptGenerator._strip_brands(text)
    assert stripped == expected
    assert ImagePromptGenerator._find_brand_word(stripped) is None


def test_strip_brands_of_only_a_logo_is_empty():
    assert ImagePromptGenerator._strip_brands("an apple logo") == ""


# ---------------------------------------------------------------- やり直し (visuals のある場面)

@patch(FACTORY_PATH)
def test_brand_body_is_retried_with_a_note(mock_factory_create):
    gen, port = _make_generator(mock_factory_create)
    port.generate = AsyncMock(side_effect=[_response(BRAND_BODY), _response(GENERIC_BODY)])
    prompt = asyncio.run(gen.generate_prompt(_passkey_scene()))
    assert prompt == gen.SEGMENT_PROMPT_PREFIX + GENERIC_BODY
    assert port.generate.await_count == 2
    retry = port.generate.call_args_list[1].args[0].user_prompt
    assert "CORRECTION:" in retry
    assert "brand check failed" in retry
    assert "Name every device generically" in retry
    assert gen.warnings == []


@patch(FACTORY_PATH)
def test_two_brand_bodies_use_generic_names(mock_factory_create):
    """やり直しでも直らないときは、一般名に置き換えた本文を使う (短い英文・汎用の文には落とさない)。"""
    gen, port = _make_generator(mock_factory_create)
    port.generate = AsyncMock(side_effect=[_response(BRAND_BODY), _response(BRAND_BODY)])
    prompt = asyncio.run(gen.generate_prompt(_passkey_scene()))
    assert port.generate.await_count == 2
    body = prompt[len(gen.SEGMENT_PROMPT_PREFIX):]
    assert prompt.startswith(gen.SEGMENT_PROMPT_PREFIX)
    assert body.startswith("A laptop and a smartphone lying on a light oak desk")
    assert "logo" not in body.lower()
    assert ImagePromptGenerator._find_brand_word(body) is None
    assert len(gen.warnings) == 1
    assert "try 1: brand check failed" in gen.warnings[0]
    assert "try 2: brand check failed" in gen.warnings[0]
    assert "used the prompt with brand names and logos removed" in gen.warnings[0]


@patch(FACTORY_PATH)
def test_brand_and_placement_failure_go_to_short_prompt(mock_factory_create):
    """一般名にしても置き場所の検査に落ちる本文は使わず、今までどおり短い英文に進む。"""
    gen, port = _make_generator(mock_factory_create)
    bad = "An iPhone router on the floor beside a sofa, matte plastic"
    port.generate = AsyncMock(side_effect=[_response(bad), _response(bad), _response(SHORT_SENTENCE)])
    prompt = asyncio.run(gen.generate_prompt(_scene()))
    assert port.generate.await_count == 3
    assert prompt.startswith(gen.SEGMENT_PROMPT_PREFIX + SHORT_SENTENCE.rstrip("."))
    retry = port.generate.call_args_list[1].args[0].user_prompt
    assert "Name every device generically" in retry and "Write the place exactly as" in retry


@patch(FACTORY_PATH)
def test_short_prompt_brand_names_are_made_generic(mock_factory_create):
    gen, port = _make_generator(mock_factory_create)
    port.generate = AsyncMock(side_effect=[
        _response(_long_body()), _response(_long_body(300)),
        _response("One closed MacBook and one iPhone on a light oak desk toward the middle of the room."),
    ])
    prompt = asyncio.run(gen.generate_prompt(_passkey_scene()))
    assert prompt.startswith(gen.SEGMENT_PROMPT_PREFIX + "One closed laptop and one smartphone on a light oak desk")
    assert ImagePromptGenerator._find_brand_word(prompt.replace(LOGO_CLAUSE, "")) is None


# ---------------------------------------------------------------- やり直し (visuals の無い場面)

@patch(FACTORY_PATH)
def test_no_visual_scene_brand_body_is_retried(mock_factory_create):
    gen, port = _make_generator(mock_factory_create)
    port.generate = AsyncMock(side_effect=[_response(BRAND_BODY), _response(GENERIC_BODY)])
    prompt = asyncio.run(gen.generate_prompt(_no_visual_scene()))
    assert prompt == gen.SEGMENT_PROMPT_PREFIX + GENERIC_BODY
    assert port.generate.await_count == 2
    assert "Name every device generically" in port.generate.call_args_list[1].args[0].user_prompt
    assert gen.warnings == []


@patch(FACTORY_PATH)
def test_no_visual_scene_two_brand_bodies_use_generic_names(mock_factory_create):
    gen, port = _make_generator(mock_factory_create)
    port.generate = AsyncMock(side_effect=[_response(BRAND_BODY), _response(BRAND_BODY)])
    prompt = asyncio.run(gen.generate_prompt(_no_visual_scene()))
    body = prompt[len(gen.SEGMENT_PROMPT_PREFIX):]
    assert body.startswith("A laptop and a smartphone lying on a light oak desk")
    assert ImagePromptGenerator._find_brand_word(body) is None
    assert "used the prompt with brand names and logos removed" in gen.warnings[0]


@patch(FACTORY_PATH)
def test_no_visual_scene_retry_error_uses_generic_names_of_first(mock_factory_create):
    gen, port = _make_generator(mock_factory_create)
    port.generate = AsyncMock(side_effect=[_response(BRAND_BODY), RuntimeError("proxy down")])
    prompt = asyncio.run(gen.generate_prompt(_no_visual_scene()))
    assert prompt[len(gen.SEGMENT_PROMPT_PREFIX):].startswith("A laptop and a smartphone")
    assert "try 2: LLM call failed (RuntimeError: proxy down)" in gen.warnings[0]


@patch(FACTORY_PATH)
def test_no_visual_scene_clean_body_is_one_call(mock_factory_create):
    gen, port = _make_generator(mock_factory_create, GENERIC_BODY)
    prompt = asyncio.run(gen.generate_prompt(_no_visual_scene()))
    assert prompt == gen.SEGMENT_PROMPT_PREFIX + GENERIC_BODY
    assert port.generate.await_count == 1


# ---------------------------------------------------------------- サムネイル背景

@patch(FACTORY_PATH)
def test_thumbnail_brand_reply_is_retried(mock_factory_create):
    brand_reply = (
        "PLACE: a quiet home office at night\n"
        "OBJECTS: a closed MacBook and an iPhone lying face down on a small wooden desk\n"
        "SURFACE: a bare dark indigo wall"
    )
    gen, port = _make_thumb_generator(mock_factory_create, brand_reply, REPLY_080)
    prompt = _run(gen)
    assert port.generate.call_count == 2
    retry = port.generate.call_args_list[1].args[0].user_prompt
    assert "OBJECTS uses a brand or logo word (\"MacBook\")" in retry
    assert "Name every device generically" in retry
    assert "smartphone lying face down" in prompt
    assert gen.warnings == []


@pytest.mark.parametrize("objects,reason_head", [
    ("a closed Samsung laptop on a wooden desk", "OBJECTS uses a brand or logo word (\"Samsung\")"),
    ("a Pixel smartphone lying face down", "OBJECTS uses a brand or logo word (\"Pixel\")"),
    ("an iPad on a stand", "OBJECTS uses a brand or logo word (\"iPad\")"),
    # galax* は 024 の拒否語 (宇宙の絵を避ける) に先に当たる。拒否されることは同じ
    ("a Galaxy smartphone lying face down", "OBJECTS uses a word that is not allowed (\"Galaxy\")"),
])
def test_thumbnail_brand_names_are_rejected(objects, reason_head):
    gen = ImagePromptGenerator.__new__(ImagePromptGenerator)
    parts, reason = gen._parse_thumbnail_parts(f"PLACE: a bedroom\nOBJECTS: {objects}\nSURFACE: a bare wall")
    assert parts is None
    assert reason.startswith(reason_head)
