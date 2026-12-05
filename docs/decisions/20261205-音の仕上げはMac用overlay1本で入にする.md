---
project: auto_radio_generator
date: 2026-12-05
---
# 音の仕上げ(間・iZotope・固定利得・Ozone)は設定 4 つで、Mac は overlay 1 本で入にする

- **選択肢**: ARG_CONFIG / config_overlay の重ね書き / 環境変数 1 つ / OS を見て自動で入
- **採用**: 重ね書き。`config/mac_audio.overlay.yaml` を書き出しの run_workflow_sync に渡す。既定は全部切
- **理由**: 022 の仕組みに合う。間とミックスは iZotope と別の設定なので Windows でも入にできる
- **捨てた理由**: 環境変数は綴りの誤りで黙って切に戻る / 自動だと Mac で比較用に切れない
- **注意点・未解決**: 同じ日にカンマ区切りで複数の overlay を重ねられるようにした(別メモ)。書き出しが既に別の overlay を渡していても足せる
