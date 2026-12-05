---
project: auto_radio_generator
date: 2026-12-05
---
# テストは Mac で流し、Windows の経路は凍結(予備)にする

- **選択肢**: Windows の試験 clone で流し続ける(arg-remote) / Mac で流す
- **採用**: Mac で流す(PM 決裁)。Windows 前提のテストは conftest の `windows_only` / `WINDOWS_ONLY_NODEIDS` で skip
- **理由**: 番組の工程で Windows にしか無い作業が無くなった。既存テストは Meiryo・ffmpeg が無ければ自分で skip する形が多い
- **捨てた理由**: テストのファイルを書き換える(Append-Only に反する)/ ファイル単位の skip(通る部分まで消える)
- **注意点・未解決**: venv は試験専用の ~/.venvs/arg-test(PM 判断 A)。Mac で 1124 passed / 31 skipped。Meiryo の概算幅でだけ落ちる 1 件は MEIRYO_ONLY_NODEIDS で skip し、BIZ UDPGothic のテストで代える
