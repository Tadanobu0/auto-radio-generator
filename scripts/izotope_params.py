"""iZotope の VST3 のパラメータの名前を出し、overlay の値が入るかを確かめる (ブリーフ 030、Mac だけ)

使い方 (ARG の直下で):
    python scripts/izotope_params.py                 # overlay に書いたプラグインのパラメータを全部出す
    python scripts/izotope_params.py --check         # overlay の値を全部入れてみて、合わない所を全部並べる
    python scripts/izotope_params.py --plugin "Ozone 12 Maximizer"   # 1 本だけ出す
    python scripts/izotope_params.py --list          # VST3 のフォルダの iZotope らしいものを並べる

音は作らない。プラグインを読み込んで名前と値を見るだけ。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from core.models.config import PluginStageConfig  # noqa: E402
from services.audio_finishing.plugin_host import (  # noqa: E402
    PluginError,
    import_pedalboard,
    resolve_plugin_path,
    set_params,
)

DEFAULT_OVERLAY = ROOT / "config" / "mac_audio.overlay.yaml"


def _stages_from_overlay(path: Path) -> list[tuple[str, str, PluginStageConfig]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out = []
    vc = (data.get("audio_synthesizer") or {}).get("voice_chain") or {}
    for role, stages in (vc.get("chains") or {}).items():
        for s in stages or []:
            out.append((f"voice_chain.{role}", vc.get("plugin_dir", "/Library/Audio/Plug-Ins/VST3"),
                        PluginStageConfig.model_validate(s)))
    master = (data.get("video_renderer") or {}).get("master") or {}
    for s in master.get("chain") or []:
        out.append(("master", master.get("plugin_dir", "/Library/Audio/Plug-Ins/VST3"),
                    PluginStageConfig.model_validate(s)))
    return out


def _dump(plugin_name: str, plugin_dir: str) -> None:
    pb = import_pedalboard()
    path = resolve_plugin_path(plugin_name, plugin_dir)
    plugin = pb.load_plugin(str(path))
    print(f"\n=== {plugin_name}  ({path})  latency={getattr(plugin, 'latency_samples', '?')}")
    for attr, param in plugin.parameters.items():
        display = getattr(param, "name", "")
        try:
            value = getattr(plugin, attr)
        except Exception as e:  # noqa: BLE001
            value = f"<読めない {e}>"
        extra = ""
        valid = getattr(param, "valid_values", None)
        if valid and len(valid) <= 40:
            extra = f"  候補={list(valid)}"
        else:
            rng = getattr(param, "range", None)
            if rng:
                extra = f"  範囲={rng}"
        print(f"  {attr:40s} | {display:32s} | {value!r}{extra}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--overlay", default=str(DEFAULT_OVERLAY))
    ap.add_argument("--plugin", help="1 本だけ出す (名前か .vst3 のパス)")
    ap.add_argument("--plugin-dir", default="/Library/Audio/Plug-Ins/VST3")
    ap.add_argument("--check", action="store_true", help="overlay の値を入れてみる")
    ap.add_argument("--list", action="store_true", help="VST3 のフォルダの iZotope らしいものを並べる")
    args = ap.parse_args()

    if args.list:
        base = Path(args.plugin_dir)
        for p in sorted(list(base.glob("*.vst3")) + list(base.glob("*/*.vst3"))):
            if any(k in p.name for k in ("Nectar", "Neutron", "Ozone", "iZotope")):
                print(p)
        return 0
    if args.plugin:
        _dump(args.plugin, args.plugin_dir)
        return 0

    stages = _stages_from_overlay(Path(args.overlay))
    if not args.check:
        seen = set()
        for _, plugin_dir, stage in stages:
            if stage.plugin not in seen:
                seen.add(stage.plugin)
                _dump(stage.plugin, plugin_dir)
        return 0

    pb = import_pedalboard()
    problems = 0
    for where, plugin_dir, stage in stages:
        label = f"{where} / {stage.plugin}"
        try:
            path = resolve_plugin_path(stage.plugin, plugin_dir)
            plugin = pb.load_plugin(str(path))
        except Exception as e:  # noqa: BLE001
            print(f"NG  {label}: {e}")
            problems += 1
            continue
        for name, value in stage.params.items():
            try:
                rec = set_params(plugin, {name: value}, label, strict=True)[name]
                print(f"OK  {label}: {name} -> {rec['attr']} = {rec['got']!r}")
            except PluginError as e:
                print(f"NG  {e}")
                problems += 1
    print(f"\n合わない所: {problems}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
