"""テスト共通フィクスチャ"""
import pytest
from pathlib import Path
from unittest.mock import patch

from core.models.config import (
    AppConfig,
    EnvSettings,
    YamlConfig,
    VideoRendererConfig,
)


@pytest.fixture(autouse=True)
def mock_gradio_launch():
    """Prevent Gradio server startup during test imports/execution."""
    with patch("gradio.blocks.Blocks.launch", autospec=True, return_value=(None, None, None)):
        yield


@pytest.fixture
def mock_app_config(tmp_path: Path) -> AppConfig:
    """テスト用のダミー AppConfig を返すフィクスチャ

    実際の .env / config.yaml を読み込まず、
    最小限のデフォルト値だけで AppConfig を構築する。
    """
    env = EnvSettings(
        PERPLEXITY_API_KEY="test-key",
        GEMINI_API_KEY="test-key",
        VOICEVOX_BASE_URL="http://localhost:50021",
    )
    yaml_config = YamlConfig(
        video_renderer=VideoRendererConfig(
            output_resolution="1920x1080",
            output_fps=30,
            bgm_volume=0.15,
            bgm_fade_in_sec=3.0,
            bgm_fade_out_sec=3.0,
            enable_spectrum=False,
            use_gpu=False,
        ),
    )
    return AppConfig(
        env=env,
        yaml=yaml_config,
        project_root=tmp_path,
    )


# ---------------------------------------------------------------------------
# テストを Mac で流すための足し物 (ブリーフ 031, 2026-12-05)
#   テストは Mac で流す。Windows の経路 (arg-remote・試験 clone) は凍結 (予備)。
#   既存のテストのファイルは変えず、ここで扱いを決める。
# ---------------------------------------------------------------------------
import os
import sys

IS_WINDOWS = sys.platform == "win32"

# 書き出しの環境 (Mac の arg-render の端末など) から流したとき、本番用の環境変数が
# テストに漏れないようにする。Windows の試験 clone ではどれも設定されていなかった。
# テストの中で要るものは各テストが monkeypatch で設定する。
# 本物の BIZ UDPGothic で測るテストは ARG_FONT_DIR ではなく ARG_TEST_FONT_DIR を見る (017)。
# このファイルはテストのモジュールより先に読まれるので、モジュールの先頭で
# 字体を探すテスト (subtitle_layout.find_subtitle_font) にも効く。
RUNTIME_ENV_VARS = (
    "ARG_FONT_DIR",
    "ARG_FONT_NAME",
    "ARG_CONFIG",
    "ARG_NO_UPLOAD",
    "ARG_REUSE_STRICT",
    "ARG_THUMBNAIL_BG",
    "ARG_YOUTUBE_DIR",
    "ARG_READING_FIXES",
)
for _name in RUNTIME_ENV_VARS:
    os.environ.pop(_name, None)

# Mac で流して「Windows でしか通らない」と分かったテストの nodeid (前方一致)。
# 例: "tests/test_foo.py::test_bar" / "tests/test_foo.py::test_bar[param]"
# 本当の不具合はここに足さない (直す)。Mac の環境の違いで落ちる物も、まず直せるかを見る。
WINDOWS_ONLY_NODEIDS: tuple[str, ...] = ()

# Meiryo の実測の幅でしか成り立たないテストの nodeid (前方一致)。字幕の字体が見つからない
# 環境 (Meiryo の無い Mac) では、既存の needs_font と同じ条件で skip する。
# 例: 下の 1 件は、Meiryo が無いと概算幅 (estimate_width、英数字を広めに見積もる) で折り返し、
# 「…」と / いう…」の改行になる。Mac の本番の字体 (BIZ UDPGothic) では起きないことを
# tests/test_subtitle_invariants_biz_031.py で確かめている (2026-12-05)。
MEIRYO_ONLY_NODEIDS: tuple[str, ...] = (
    "tests/test_subtitle_invariants_real_scripts.py::test_no_line_starts_with_particle_or_bound_word[20260714_hugging-face]",
)

# 1 にすると Windows 以外でも windows_only・Meiryo 専用のテストを流す (原因を調べるとき)
RUN_WINDOWS_ONLY_ENV = "ARG_TEST_RUN_WINDOWS_ONLY"


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "windows_only: Windows でしか通らないテスト (Windows 以外では skip。ブリーフ 031)",
    )


def pytest_collection_modifyitems(config, items):
    if IS_WINDOWS or os.environ.get(RUN_WINDOWS_ONLY_ENV) == "1":
        return
    skip = pytest.mark.skip(reason="Windows でしか通らない (Windows の経路は凍結・予備。ブリーフ 031)")
    skip_meiryo = pytest.mark.skip(reason="Meiryo が無い環境では描画幅を測れない (概算幅で折り返す。ブリーフ 031)")
    has_subtitle_font = None
    for item in items:
        if item.get_closest_marker("windows_only") or item.nodeid.startswith(WINDOWS_ONLY_NODEIDS):
            item.add_marker(skip)
        elif item.nodeid.startswith(MEIRYO_ONLY_NODEIDS):
            if has_subtitle_font is None:
                from services.audio_synthesis import subtitle_layout as _sl

                has_subtitle_font = _sl.find_subtitle_font() is not None
            if not has_subtitle_font:
                item.add_marker(skip_meiryo)
