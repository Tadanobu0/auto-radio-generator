"""サムネイルの型 genre_panel (ブリーフ 033、PM 12/6 17:25 決定)。

- video_renderer.thumbnail_style: legacy (既定、今までどおり) | genre_panel
- 台本の metadata.thumbnail_genre / thumbnail_emphasis を読み捨てずにサムネイルの段まで運ぶ
- genre_panel の背景は縦長 (832x1024)・主役を真ん中・型の見た目 (IT の画面は暗いガラス)
- 題は 1〜3 行で色面いっぱいに一番大きく (文節優先・字の種類の変わり目とて形の後でも切る)
- 太らせる縁は 1/90 (v2 の 1/40 で画数の多い字の中が潰れた)
"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from PIL import Image

import workflow
from core.interfaces.llm_port import LLMResponse
from core.models.config import load_config
from core.models.usage import LLMUsage
from core.models.verified_script import VerifiedScript
from services.media_processing import genre_thumbnail as gt

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "tests" / "fixtures" / "verified_script_sample.json"
BOLD = Path("/Users/tada/radio-fonts/BIZUDPGothic-Bold.ttf")
needs_bold = pytest.mark.skipif(not BOLD.is_file(), reason="BIZ UDPGothic Bold (本番の Mac の字体) が無い")


def _vs(**meta) -> VerifiedScript:
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    data["metadata"].update(meta)
    return VerifiedScript.model_validate(data)


# ---------------------------------------------------------------------------
# 台本の欄
# ---------------------------------------------------------------------------
def test_verified_script_keeps_thumbnail_fields():
    title = _vs().metadata.thumbnail_title
    vs = _vs(thumbnail_genre="it", thumbnail_emphasis=title[:2])
    assert vs.metadata.thumbnail_genre == "it"
    assert vs.metadata.thumbnail_emphasis == title[:2]


def test_verified_script_without_thumbnail_fields_is_unchanged():
    vs = _vs()
    assert vs.metadata.thumbnail_genre is None
    assert vs.metadata.thumbnail_emphasis is None


def test_unknown_genre_is_not_rejected_and_becomes_life():
    vs = _vs(thumbnail_genre="gadget", thumbnail_emphasis="題に無い語")
    assert gt.panel_fields_from_verified_script(vs) == {"genre": "life", "emphasis": ""}


@pytest.mark.parametrize("value,expected", [
    ("health", "health"), ("IT", "it"), (" life ", "life"), (None, "life"), ("", "life"), ("food", "life"),
])
def test_normalize_genre(value, expected):
    assert gt.normalize_genre(value) == expected


def test_normalize_emphasis_only_keeps_a_substring_of_the_title():
    assert gt.normalize_emphasis("冬のビタミンD足りてる？", "ビタミンD") == "ビタミンD"
    assert gt.normalize_emphasis("冬のビタミンD足りてる？", "ビタミンC") == ""
    assert gt.normalize_emphasis("冬のビタミンD足りてる？", None) == ""


def test_panel_fields_without_a_script_are_life_without_emphasis():
    assert gt.panel_fields_from_verified_script(None) == {"genre": "life", "emphasis": ""}


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
def test_default_style_is_legacy_and_overlay_turns_genre_panel_on(monkeypatch):
    monkeypatch.delenv("ARG_CONFIG", raising=False)
    assert load_config(ROOT).yaml.video_renderer.thumbnail_style == "legacy"
    v = load_config(ROOT, overlay="config/thumbnail_panel.overlay.yaml").yaml.video_renderer
    assert (v.thumbnail_style, v.thumbnail_panel_width, v.thumbnail_panel_height) == ("genre_panel", 832, 1024)


def _cfg(style="legacy", mode="static"):
    return SimpleNamespace(yaml=SimpleNamespace(
        video_renderer=SimpleNamespace(thumbnail_style=style, thumbnail_background_mode=mode,
                                       thumbnail_panel_width=832, thumbnail_panel_height=1024),
        paths=SimpleNamespace(background_image="bg.png"),
    ))


def test_thumbnail_panel_options():
    phase = SimpleNamespace(verified_script=_vs(thumbnail_genre="health"))
    assert workflow.thumbnail_panel_options(_cfg("legacy"), phase) is None
    assert workflow.thumbnail_panel_options(_cfg("something"), phase) is None
    assert workflow.thumbnail_panel_options(_cfg("genre_panel"), phase) == {"genre": "health", "emphasis": ""}
    assert workflow.thumbnail_panel_options(_cfg("genre_panel"), None) == {"genre": "life", "emphasis": ""}


# ---------------------------------------------------------------------------
# 題の分け方と描画
# ---------------------------------------------------------------------------
@needs_bold
@pytest.mark.parametrize("title,lines", [
    ("冬のビタミンD足りてる？", ["冬の", "ビタミンD", "足りてる？"]),
    ("AIは1社に決めなくていい", ["AIは1社に", "決めなくて", "いい"]),
    ("加湿器の選び方と手入れ", ["加湿器の", "選び方と", "手入れ"]),
    ("寝る前のスマホは悪いのか", ["寝る前の", "スマホは", "悪いのか"]),
])
def test_layout_of_the_033_titles(title, lines):
    x0, y0, x1, y1 = gt.TEXT_BOX
    got, size = gt.layout_title(title, gt._Fonts(BOLD), x1 - x0, y1 - y0)
    assert got == lines
    assert size >= 130  # 幅 320px で 32px 以上


@needs_bold
def test_short_title_takes_the_layout_with_the_largest_letters():
    x0, y0, x1, y1 = gt.TEXT_BOX
    fonts = gt._Fonts(BOLD)
    lines, size = gt.layout_title("結露対策", fonts, x1 - x0, y1 - y0)
    # 1 行より 2 字ずつ 2 行の方が字が大きい
    assert lines == ["結露", "対策"]
    assert size > gt.fit_size(fonts, ["結露対策"], x1 - x0, y1 - y0)


def test_cut_points_include_script_change_and_te_form():
    _budoux, extra = gt.cut_points("冬のビタミンD足りてる？")
    assert 7 in extra  # ビタミンD|足りてる
    assert 6 not in extra  # ビタミン|D (語の中) では切らない
    _budoux, extra = gt.cut_points("AIは1社に決めなくていい")
    assert "AIは1社に決めなくて".__len__() in extra


def test_fatten_is_thinner_than_v2():
    for size in (100, 134, 162, 200):
        _outline, fatten = gt.stroke_widths(size)
        assert fatten <= max(1, size // 90) < max(2, size // 40)


@needs_bold
def test_render_puts_text_on_the_panel_and_the_background_on_the_right():
    bg = Image.new("RGB", (832, 1024), (200, 0, 200))
    img, info = gt.render_genre_panel("加湿器の選び方と手入れ", bg, "it", "加湿器", "2026.12.06", BOLD)
    assert img.size == (1280, 720)
    assert info["genre"] == "it" and info["emphasis"] == "加湿器"
    assert img.getpixel((1100, 400)) == (200, 0, 200) or img.getpixel((1100, 400))[1] < 20  # 右の面は背景
    assert img.getpixel((20, 700)) == gt.GENRES["it"].base  # 左下は型の色面
    # 文字は色面の中だけ (境目の手前): 境目より右の列に白い文字が無い
    for y in range(140, 690, 10):
        edge = int(793 + 30 - 90 * y / 720)
        for x in range(edge + 6, edge + 40):
            assert img.getpixel((x, y)) != (255, 255, 255)


def test_generator_writes_png_without_font(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(gt, "panel_font_path", lambda: None)
    bg = tmp_path / "bg.png"
    Image.new("RGB", (768, 432), (10, 10, 10)).save(bg)
    out = gt.GenreThumbnailGenerator().generate("題", bg, tmp_path / "t.png", thumbnail_title="冬の結露対策",
                                                genre="health", emphasis="結露")
    assert Image.open(out).size == (1280, 720)


# ---------------------------------------------------------------------------
# 背景のプロンプト
# ---------------------------------------------------------------------------
FACTORY_PATH = "services.script_generation.image_prompt_generator.LLMAdapterFactory.create"
REPLY = (
    "PLACE: a quiet home office at night\n"
    "OBJECTS: one open laptop on a wooden desk\n"
    "SURFACE: a bare pale beige wall"
)


def _prompt_generator(mock_create, *replies):
    from services.script_generation.image_prompt_generator import ImagePromptGenerator

    port = Mock()
    port.generate = AsyncMock(side_effect=[
        LLMResponse(content=r, usage=LLMUsage(provider="ollama", model_name="m", input_tokens=1, output_tokens=1,
                                              request_count=1), finish_reason="stop")
        for r in replies
    ])
    mock_create.return_value = port
    config = Mock()
    config.yaml.script_generator.orchestrator.curator_model = "m"
    return ImagePromptGenerator(config)


@patch(FACTORY_PATH)
def test_panel_prompt_is_portrait_with_the_genre_look(mock_create):
    gen = _prompt_generator(mock_create, REPLY)
    prompt = asyncio.run(gen.generate_thumbnail_scene_prompt("AI", "要約", "題", None, panel_genre="it"))
    assert prompt.startswith(gen.SEGMENT_PROMPT_PREFIX)
    assert "portrait orientation" in prompt and "large and centered" in prompt
    assert "one open laptop on a wooden desk" in prompt
    assert "dark glass" in prompt and "never bright or white" in prompt  # IT の画面は暗く (033 の直し)
    assert "pale beige wall" not in prompt  # 面は型の見た目 (LLM の SURFACE は使わない)
    assert "right third" not in prompt
    assert len(prompt) <= gen.MAX_SEGMENT_PROMPT_CHARS


@patch(FACTORY_PATH)
def test_legacy_prompt_is_unchanged_without_panel_genre(mock_create):
    gen = _prompt_generator(mock_create, REPLY)
    prompt = asyncio.run(gen.generate_thumbnail_scene_prompt("AI", "要約", "題", None))
    assert "In the right third of the frame" in prompt and "pale beige wall" in prompt
    assert "portrait" not in prompt


@patch(FACTORY_PATH)
def test_panel_prompt_fallback_keeps_the_panel_frame(mock_create):
    bad = "nothing usable"
    gen = _prompt_generator(mock_create, bad, bad)
    prompt = asyncio.run(gen.generate_thumbnail_scene_prompt("AI", "要約", "題", None, panel_genre="health"))
    assert "portrait orientation" in prompt and "warm white wall" in prompt


@pytest.mark.parametrize("genre", ["health", "it", "life"])
def test_every_genre_has_a_look(genre):
    look = gt.GENRE_LOOK[genre]
    assert look["surface"] and look["light"]


def test_background_generator_switches_to_the_panel_size(monkeypatch):
    from services.media_processing import comfyui_client, thumbnail_background_generator as tbg

    class _Client:
        def __init__(self, config):
            self.width, self.height = 768, 432

    monkeypatch.setattr(comfyui_client, "ComfyUIClient", _Client)
    monkeypatch.setattr(tbg, "ImagePromptGenerator", lambda config: Mock())
    config = SimpleNamespace(yaml=SimpleNamespace(
        image_provider="comfyui",
        video_renderer=SimpleNamespace(thumbnail_panel_width=832, thumbnail_panel_height=1024),
    ))
    legacy = tbg.ThumbnailBackgroundGenerator(config)
    assert (legacy.image_client.width, legacy.image_client.height) == (768, 432)
    panel = tbg.ThumbnailBackgroundGenerator(config, panel_genre="it")
    assert (panel.image_client.width, panel.image_client.height) == (832, 1024)


# ---------------------------------------------------------------------------
# workflow のサムネイルの段
# ---------------------------------------------------------------------------
class _Callbacks:
    def __init__(self):
        self.logs = []

    def log(self, message):
        self.logs.append(message)


def test_generate_thumbnail_assets_uses_the_panel_generator(monkeypatch, tmp_path: Path):
    calls = []

    class _Panel:
        def generate(self, **kwargs):
            calls.append(kwargs)
            self.last_info = {"genre": kwargs["genre"], "emphasis": kwargs["emphasis"], "size": 160, "lines": []}

    class _Legacy:
        def generate(self, **kwargs):  # pragma: no cover - 呼ばれない想定
            raise AssertionError("legacy の ThumbnailGenerator が呼ばれた")

    monkeypatch.setattr(gt, "GenreThumbnailGenerator", _Panel)
    monkeypatch.setattr(workflow, "ThumbnailGenerator", _Legacy)
    path, _t = asyncio.run(workflow._generate_thumbnail_assets(
        config=_cfg("genre_panel"), output_base=tmp_path, project_root=tmp_path, theme="t",
        script=SimpleNamespace(title="台本", description="概要"), visual_identity=None,
        generated_metadata={"title": "動画", "thumbnail_title": "加湿器の選び方"},
        skip_thumbnail_in_mock=False, callbacks=_Callbacks(),
        thumbnail_panel={"genre": "life", "emphasis": "加湿器"},
    ))
    assert path == tmp_path / "thumbnail.png"
    assert calls[0]["genre"] == "life" and calls[0]["emphasis"] == "加湿器"
    assert calls[0]["thumbnail_title"] == "加湿器の選び方"


def test_images_only_candidates_pass_the_genre_to_the_background(monkeypatch, tmp_path: Path):
    made = []

    class _BgGen:
        def __init__(self, config, output_dir=None, **kwargs):
            made.append(kwargs)

        async def build_prompt(self, *a, **k):
            return "PROMPT"

        async def generate(self, output_path, **kwargs):
            Image.new("RGB", (832, 1024), (1, 2, 3)).save(output_path)
            return output_path

    monkeypatch.setattr(workflow, "ThumbnailBackgroundGenerator", _BgGen)
    options = SimpleNamespace(
        is_regen=lambda key: False, reuse_thumbnail=None, prompt_overrides={}, picks={}, reuse_dir=None,
        candidate_seeds=lambda key, prev, regen: [11, 12],
    )
    path, _t, warnings, info = asyncio.run(workflow.generate_images_only_thumbnail_candidates(
        config=_cfg("genre_panel", mode="dynamic"), output_base=tmp_path, theme="t",
        script=SimpleNamespace(title="題", description="概要"), visual_identity=None,
        callbacks=_Callbacks(), scene_options=options, thumbnail_panel={"genre": "it", "emphasis": ""},
    ))
    assert path == tmp_path / "thumbnail_bg.png" and path.is_file()
    assert made == [{"panel_genre": "it"}]
    assert info["thumbnail_style"] == "genre_panel" and info["thumbnail_genre"] == "it"
    manifest = json.loads((tmp_path / "scene_images.json").read_text(encoding="utf-8"))
    assert manifest["thumbnail_bg"]["thumbnail_genre"] == "it"


def test_images_only_legacy_constructs_the_generator_as_before(monkeypatch, tmp_path: Path):
    made = []

    class _BgGen:
        def __init__(self, config, output_dir=None, **kwargs):
            made.append(kwargs)

        async def generate(self, output_path, **kwargs):
            Image.new("RGB", (768, 432)).save(output_path)
            return output_path

    monkeypatch.setattr(workflow, "ThumbnailBackgroundGenerator", _BgGen)
    path, _t, _w = asyncio.run(workflow.generate_images_only_thumbnail_bg(
        config=_cfg("legacy", mode="dynamic"), output_base=tmp_path, theme="t",
        script=SimpleNamespace(title="題", description="概要"), visual_identity=None, callbacks=_Callbacks(),
    ))
    assert path.is_file() and made == [{}]
