---
project: auto_radio_generator
date: 2026-12-06
---
# サムネイルの genre_panel は別の overlay で入にする

- **選択肢**: config/mac_render.overlay.yaml に足す / 別の config/thumbnail_panel.overlay.yaml
- **採用**: 別のファイル(PM 確認待ち、報告 033 の D1)
- **理由**: 032 の試験 2 件が mac_render の中身を完全一致で固定しており、既存の試験を変えない決まりに触れる。画像段(b70 の overlay)にも重ねる必要があり、同じ 1 本を両方に足せば済む
- **捨てた理由**: mac_render に足すと試験の書き換えと、画像段にも mac_render を重ねる変更が要る
- **注意点・未解決**: radio_director は画像段と書き出しの両方にこの overlay を足す。PM 決定(12/6 17:25): v2 で本番に入れる、既定は legacy
