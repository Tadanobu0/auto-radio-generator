"""サムネイル genre_panel の題の字体と札の作り (ブリーフ 034、PM 12/6 20:43 決定)。

- video_renderer.thumbnail_title_font: ARG_FONT_DIR からのファイル名 (既定は空 = 書き出しの字体のまま)
  - ファイルが無い・ARG_FONT_DIR が無い → 書き出しの字体で描いて WARN
  - 題の字が字体の cmap に無い → その題だけ書き出しの字体で描いて WARN
- video_renderer.thumbnail_tag_style: plain (既定、033 の札) | sticker (地を濃い色・字は題の字体の白・強調色の影)
- 制作日はいつも書き出しの字体
"""
import asyncio
import logging
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageChops

import workflow
from core.models.config import load_config
from services import render_fonts
from services.media_processing import genre_thumbnail as gt

ROOT = Path(__file__).resolve().parent.parent
BOLD = Path("/Users/tada/radio-fonts/BIZUDPGothic-Bold.ttf")
needs_bold = pytest.mark.skipif(not BOLD.is_file(), reason="BIZ UDPGothic Bold (本番の Mac の字体) が無い")


def _bg() -> Image.Image:
    return Image.new("RGB", (832, 1024), (200, 0, 200))


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
def test_defaults_keep_033_and_overlay_turns_mochiy_and_sticker_on(monkeypatch):
    monkeypatch.delenv("ARG_CONFIG", raising=False)
    v = load_config(ROOT).yaml.video_renderer
    assert (v.thumbnail_title_font, v.thumbnail_tag_style) == ("", "plain")
    v = load_config(ROOT, overlay="config/thumbnail_panel.overlay.yaml").yaml.video_renderer
    assert v.thumbnail_style == "genre_panel"
    assert (v.thumbnail_title_font, v.thumbnail_tag_style) == ("MochiyPopOne-Regular.ttf", "sticker")


# ---------------------------------------------------------------------------
# 字体の解決
# ---------------------------------------------------------------------------
def test_empty_title_font_is_none():
    assert gt.resolve_title_font("") is None
    assert gt.resolve_title_font(None) is None


def test_title_font_without_font_dir_warns(monkeypatch, caplog):
    monkeypatch.delenv(render_fonts.ENV_FONT_DIR, raising=False)
    with caplog.at_level(logging.WARNING, logger=gt.logger.name):
        assert gt.resolve_title_font("MochiyPopOne-Regular.ttf") is None
    assert "MochiyPopOne-Regular.ttf" in caplog.text


def test_missing_title_font_file_warns(monkeypatch, tmp_path: Path, caplog):
    monkeypatch.setenv(render_fonts.ENV_FONT_DIR, str(tmp_path))
    with caplog.at_level(logging.WARNING, logger=gt.logger.name):
        assert gt.resolve_title_font("MochiyPopOne-Regular.ttf") is None
    assert "ありません" in caplog.text


def test_title_font_in_font_dir_is_found(monkeypatch, tmp_path: Path):
    (tmp_path / "MochiyPopOne-Regular.ttf").write_bytes(b"x")
    monkeypatch.setenv(render_fonts.ENV_FONT_DIR, str(tmp_path))
    assert gt.resolve_title_font(" MochiyPopOne-Regular.ttf ") == tmp_path / "MochiyPopOne-Regular.ttf"


# ---------------------------------------------------------------------------
# 字の有無
# ---------------------------------------------------------------------------
def test_missing_chars_uses_the_cmap(monkeypatch):
    monkeypatch.setattr(render_fonts, "read_font_chars", lambda path: frozenset(map(ord, "寝る前のスマホ")))
    assert gt.missing_chars(Path("x.ttf"), "寝る前の スマホ") == ""
    assert gt.missing_chars(Path("x.ttf"), "𠮟られる前の𠮟") == "𠮟られ"


def test_unreadable_font_counts_every_char_as_missing(tmp_path: Path, caplog):
    bad = tmp_path / "bad.ttf"
    bad.write_bytes(b"\x00\x01\x00\x00" + b"\x00" * 8)
    with caplog.at_level(logging.WARNING, logger=gt.logger.name):
        assert gt.missing_chars(bad, "題 題") == "題"


@needs_bold
def test_read_font_chars_on_the_real_font():
    chars = render_fonts.read_font_chars(BOLD)
    assert all(ord(c) in chars for c in "寝る前のスマホ加湿器𠮟")
    assert 0xE000 not in chars  # 私用領域


# ---------------------------------------------------------------------------
# 描画
# ---------------------------------------------------------------------------
@pytest.fixture
def fake_title_font(tmp_path: Path, monkeypatch):
    """BIZ の写しを「題の字体」にし、cmap から 𠮟 だけを抜いた扱いにする (字が無い時の戻りを見る)。"""
    path = tmp_path / "FakeTitle-Regular.ttf"
    shutil.copyfile(BOLD, path)
    real = render_fonts.read_font_chars

    def chars(p):
        got = real(BOLD)
        return got - {ord("𠮟")} if Path(p).name == path.name else real(p)

    monkeypatch.setattr(render_fonts, "read_font_chars", chars)
    return path


@needs_bold
def test_title_uses_the_title_font(fake_title_font):
    _img, info = gt.render_genre_panel("寝る前のスマホは悪いのか", _bg(), "health", "スマホ", "2026.12.06", BOLD,
                                       title_font_path=fake_title_font)
    assert info["title_font"] == fake_title_font.name and info["missing_chars"] == ""


@needs_bold
def test_title_with_a_missing_char_falls_back_to_the_render_font(fake_title_font, caplog):
    with caplog.at_level(logging.WARNING, logger=gt.logger.name):
        img, info = gt.render_genre_panel("𠮟られる前に", _bg(), "life", "", "2026.12.06", BOLD,
                                          title_font_path=fake_title_font)
    assert info["missing_chars"] == "𠮟" and info["title_font"] == BOLD.name
    assert "𠮟" in caplog.text
    plain, _ = gt.render_genre_panel("𠮟られる前に", _bg(), "life", "", "2026.12.06", BOLD)
    assert ImageChops.difference(img, plain).getbbox() is None  # 字体を指定しない時と同じ絵


@needs_bold
def test_date_always_uses_the_render_font(fake_title_font, monkeypatch):
    used = []
    original = gt._draw_date

    def record(img, fonts, date):
        used.append(fonts.path)
        return original(img, fonts, date)

    monkeypatch.setattr(gt, "_draw_date", record)
    gt.render_genre_panel("寝る前の", _bg(), "health", "", "2026.12.06", BOLD,
                          title_font_path=fake_title_font, tag_style="sticker")
    assert used == [BOLD]


@needs_bold
@pytest.mark.parametrize("style,inside,below", [
    ("plain", (255, 255, 255), gt.GENRES["it"].base),
    ("sticker", gt.GENRES["it"].dark, gt.GENRES["it"].accent),
])
def test_tag_style(style, inside, below):
    img, info = gt.render_genre_panel("AIは1社に絞らない", _bg(), "it", "1社", "2026.12.06", BOLD, tag_style=style)
    assert info["tag_style"] == style
    assert img.getpixel((44, 50)) == inside  # 札の中 (字の左)
    assert img.getpixel((100, 124)) == below  # 札のすぐ下: sticker は強調色の影


@needs_bold
def test_unknown_tag_style_is_plain(caplog):
    with caplog.at_level(logging.WARNING, logger=gt.logger.name):
        img, info = gt.render_genre_panel("題です", _bg(), "it", "", "2026.12.06", BOLD, tag_style="neon")
    assert info["tag_style"] == "plain" and "neon" in caplog.text
    plain, _ = gt.render_genre_panel("題です", _bg(), "it", "", "2026.12.06", BOLD)
    assert ImageChops.difference(img, plain).getbbox() is None


@needs_bold
def test_generator_falls_back_when_the_file_is_missing(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(gt, "panel_font_path", lambda: BOLD)
    monkeypatch.setenv(render_fonts.ENV_FONT_DIR, str(tmp_path))
    bg = tmp_path / "bg.png"
    _bg().save(bg)
    gen = gt.GenreThumbnailGenerator()
    gen.generate("題", bg, tmp_path / "t.png", thumbnail_title="寝る前のスマホ", genre="health",
                 title_font="MochiyPopOne-Regular.ttf", tag_style="sticker")
    assert gen.last_info["title_font"] == BOLD.name
    assert gen.last_info["title_font_requested"] == "MochiyPopOne-Regular.ttf"
    assert gen.last_info["tag_style"] == "sticker"


def test_generator_defaults_are_unchanged_without_font(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(gt, "panel_font_path", lambda: None)
    bg = tmp_path / "bg.png"
    Image.new("RGB", (768, 432), (10, 10, 10)).save(bg)
    gen = gt.GenreThumbnailGenerator()
    gen.generate("題", bg, tmp_path / "t.png", thumbnail_title="冬の結露対策", genre="health")
    assert gen.last_info["tag_style"] == "plain" and gen.last_info["title_font_requested"] == ""


# ---------------------------------------------------------------------------
# workflow のサムネイルの段
# ---------------------------------------------------------------------------
class _Callbacks:
    def __init__(self):
        self.logs = []

    def log(self, message):
        self.logs.append(message)


def _cfg(**video):
    base = dict(thumbnail_style="genre_panel", thumbnail_background_mode="static",
                thumbnail_panel_width=832, thumbnail_panel_height=1024)
    base.update(video)
    return SimpleNamespace(yaml=SimpleNamespace(video_renderer=SimpleNamespace(**base),
                                                paths=SimpleNamespace(background_image="bg.png")))


def _run_panel(monkeypatch, tmp_path: Path, config, last_info: dict):
    calls = []

    class _Panel:
        def generate(self, **kwargs):
            calls.append(kwargs)
            self.last_info = {"genre": "life", "emphasis": "", "size": 160, "lines": [], **last_info}

    monkeypatch.setattr(gt, "GenreThumbnailGenerator", _Panel)
    callbacks = _Callbacks()
    asyncio.run(workflow._generate_thumbnail_assets(
        config=config, output_base=tmp_path, project_root=tmp_path, theme="t",
        script=SimpleNamespace(title="台本", description="概要"), visual_identity=None,
        generated_metadata={"title": "動画", "thumbnail_title": "加湿器の選び方"},
        skip_thumbnail_in_mock=False, callbacks=callbacks, thumbnail_panel={"genre": "life", "emphasis": ""},
    ))
    return calls, callbacks.logs


def test_workflow_passes_the_title_font_and_tag_style(monkeypatch, tmp_path: Path):
    calls, logs = _run_panel(
        monkeypatch, tmp_path, _cfg(thumbnail_title_font="MochiyPopOne-Regular.ttf", thumbnail_tag_style="sticker"),
        {"title_font": "MochiyPopOne-Regular.ttf", "title_font_requested": "MochiyPopOne-Regular.ttf",
         "missing_chars": "", "tag_style": "sticker"},
    )
    assert calls[0]["title_font"] == "MochiyPopOne-Regular.ttf" and calls[0]["tag_style"] == "sticker"
    assert not any("[WARN]" in m for m in logs)
    assert any("字体 MochiyPopOne-Regular.ttf・札 sticker" in m for m in logs)


def test_workflow_defaults_when_the_config_has_no_034_fields(monkeypatch, tmp_path: Path):
    calls, _logs = _run_panel(monkeypatch, tmp_path, _cfg(), {})
    assert calls[0]["title_font"] == "" and calls[0]["tag_style"] == "plain"


@pytest.mark.parametrize("info,needle", [
    ({"title_font": "BIZUDPGothic-Bold.ttf", "missing_chars": "𠮟"}, "無い字 '𠮟'"),
    ({"title_font": "BIZUDPGothic-Bold.ttf", "missing_chars": ""}, "を使えないため"),
])
def test_workflow_warns_on_fallback(monkeypatch, tmp_path: Path, info, needle):
    info = {"title_font_requested": "MochiyPopOne-Regular.ttf", "tag_style": "sticker", **info}
    _calls, logs = _run_panel(monkeypatch, tmp_path, _cfg(thumbnail_title_font="MochiyPopOne-Regular.ttf"), info)
    assert any(m.startswith("[WARN]") and needle in m for m in logs)
