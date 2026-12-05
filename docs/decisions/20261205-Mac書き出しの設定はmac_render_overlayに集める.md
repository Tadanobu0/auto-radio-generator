---
project: auto_radio_generator
date: 2026-12-05
---
# Mac の書き出しの設定は mac_render.overlay.yaml に集める(ブリーフ 032)

- **選択肢**: config.yaml の use_gpu を false に / コードで OS を見て切り替え / Mac 用 overlay に集める
- **採用**: `config/mac_render.overlay.yaml`(`video_renderer.use_gpu: false`)。radio_director が常に先頭に重ねる前提
- **理由**: Windows の既定値・テストは凍結のまま変えない方針(031)。設定で見える形にする
- **捨てた理由**: 既定値を変えると Windows の値が変わる / OS 判定は見えない分岐が増える
- **併せて**: 1 枚画像の経路の音は、fixed_gain なら AudioTrackRenderer で先に作って載せる(ffmpeg 1 本の式に写すと Ozone が通らない)
- **注意点・未解決**: radio_director 側で overlay を先頭に足す 1 行は別ジョブ
