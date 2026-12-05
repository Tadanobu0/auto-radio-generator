# Auto Radio Generator - CLAUDE.md

## インターフェース仕様書

リサーチパイプラインと台本生成パイプラインの
インターフェース仕様書を必ず参照すること。

場所: `/mnt/e/windsurf/life-update-radio-specs/interface_spec.md`

### 参照タイミング
- research_brief.jsonのフィールドを参照するとき
- 新機能を実装するとき
- 品質基準を変更するとき

### 更新ルール
仕様書を変更する場合は:
1. `/mnt/e/windsurf/life-update-radio-specs/interface_spec.md` を編集
2. git commit & push
3. リサーチ側パイプラインに変更を共有する

補足 (2026-07-16): specs リポジトリ (SSOT) は commit 後に**即 push** すること。
未 push 期間は複数クローン・複数セッション間の分岐リスク期間となるため
(2026-07-15 の分岐事故で実証)。コード系リポジトリの「push は手動」運用の例外。
編集前の標準手順 (status / log / pull --rebase / backlog 節構造確認) は
specs リポジトリ側の CLAUDE.md を参照。

## テストと Windows の経路(2026-12-05 PM 決裁、ブリーフ 031)

- テストは **Mac** で流す。ジョブはテストまで自分で済ませる:
  `/Users/tada/.venvs/arg-test/bin/python -m pytest -q -rf`(試験専用の venv。本番の ~/arg-render には触らない。
  requirements.txt を変えたら `uv pip install --python /Users/tada/.venvs/arg-test/bin/python -r requirements.txt`)
- main に入ると、merge の直後に Mac の ~/arg-render がそのコミットに揃い、次の書き出しから効く
- **Windows の経路は凍結(予備)**。arg-remote(`sync` → `test -q`、Windows の試験 clone)は
  手順として残すが通常は使わない。Windows 向けのコード(Meiryo・ffmpeg.exe・Windows パス・NVENC)は
  消さない・変えない・作り込まない
- main への取り込みを「Windows 本番への配備」として扱わない
- 既存テストは変えない。Mac で落ちる Windows 前提のテストは `tests/conftest.py` の
  `windows_only` / `WINDOWS_ONLY_NODEIDS`(Meiryo の実測でしか成り立たない物は `MEIRYO_ONLY_NODEIDS`)で skip する。
  本当の不具合はそこへ足さず直す
