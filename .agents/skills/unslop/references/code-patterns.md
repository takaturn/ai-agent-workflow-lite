# コードの slop パターン (Python・shell)

出典: iuliandita/skills code-simplification の maintainability-patterns.md / reduction-patterns.md / python.md / shell.md を要約し、このリポジトリ向けに絞った。出典と許諾は `../NOTICE.md` にある。ruff が見る規則は重ねて書かない。消さないものは `SKILL.md` の「消さないもの」に従う。

## 共通

- Noise — 隣の行を言い直すコメント、装飾的な区切りコメント、使い道のない中間変数、コメントアウトされたコード。
- Soul (過剰設計) — 実装が1つだけの基底クラス、常に同じものを返す factory、引数を流すだけの関数、`utils` 置き場。境界の分離や実際の差し替えに効いていない抽象。
- Lies (根拠なし) — もっともらしいが実在しない import・メソッド・CLI フラグ・設定キー・JSON フィールド。`gh`・`git`・`herdr`・`claude` のフラグは `--help` で確かめてから使われているかを見る。
- エラー処理 — そのまま再送出する except、必須の設定に黙ってデフォルト値を入れる `dict.get(k, {})`、失敗を隠すラッパー。
- テスト — 実装を写しただけのモック、呼び出し回数だけのアサーション、アサーションの無いテスト、ほぼ同じケースの重複 (統合を提案)。テストを増やすより既存ケースの拡張を優先する（`tests/README.md`）。

## Leave alone の例

- 認証・検証・`finally` の後始末・retry・ログ・境界での型変換。コードが多いというだけでは指摘しない。

## 削除の証明の例

死んだコードからしか到達しない塊は1件の候補にまとめる。置き換え済みと言うには、置き換え先と、呼び出し元の移行と、fallback に使われていないことを確かめる。

## Python (対象は 3.9)

- Class-for-Everything (Soul) — static だけのクラス、1回作って保存しないクラス、属性の箱だけのクラス。→ 関数、`dataclass`、`NamedTuple`、dict。
- AI-Native Tells (Lies/Soul) — 検証全体を包む広い try/except、ログして再送出するだけのブロック、1関数のためだけの dataclass、`MagicMock` 頼みのテスト。Python らしいが実在しないメソッド、JS/Java 由来の書き方。→ 境界で一度検証、狭い例外、振る舞いのアサーション。
- Dependency Creep (Lies) — 標準ライブラリで足りる用途への依存追加。このリポジトリのスクリプトは標準ライブラリだけで動く。そのため依存の追加自体を指摘する。
- God-Module (Soul) — 共通処理の置き場が膨らんだら、ドメイン別に分ける提案。行数だけでは欠陥にしない。
- 3.10 以降が必要な書き換え (`X | None` の実行時評価、`match` など) は提案しない。

## Shell

- Missing Safety (Lies) — クォートされていない変数展開、cleanup の `trap` が無い一時ファイル。
- Over-Defensive (Soul) — `set -e` 下での手動 `$?` チェック、広い `|| true`、`2>/dev/null || true` で失敗を握りつぶすこと。例外: `grep`・`diff` の終了コード1は情報。
- AI-Native Tells (Lies) — 似たツールから借りた架空のフラグ (`--json`・`--yes`・`--force`)、決定的なローカルコマンドへの retry/sleep。スクリプト内でのツールの自動インストール。
- Stale — バッククォート → `$()`、`which` → `command -v`、`echo -e` → `printf`。
- shellcheck はこのリポジトリで設定されていない。`bash -n` は通常の承認に従う（`SKILL.md` の「実行してよいチェック」）。
