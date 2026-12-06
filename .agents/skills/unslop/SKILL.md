---
name: unslop
description: Root-only report of slop (dead code, empty defensive code, over-engineering, invented APIs or flags, comments that restate code, weak tests, padded or duplicated prose that textlint does not catch) in a diff or files, with proof that each removal is safe. Report only - it grants no edit, delete, commit or publish authority. Not for child agents. Root uses it when asked to check for slop, redundancy or over-engineering, or when Root reviews its own diff before commit; not for ordinary refactoring or "clean this up" requests, which go to /simplify or normal work.
---

# unslop — 報告専用の削減監査（Root のみ）

量はあるが価値のない部分を、消してよい根拠付きで見つけて報告する。SPEC: Issue #122。出典と許諾は [NOTICE.md](NOTICE.md)。

## 使う人と権限

- 使うのは Root だけとする。子のエージェント（Reader、Reviewer、Writer）には読ませない。`ai-writing-lint` と同じく文章による運用の決まりで、仕組みでは止めない。
- 報告だけを行う。ソースとテストを編集しない。報告は会話の中に返し、ファイルに保存しない。
- 分類の Do now は「Root が次に直す候補」という意味で、編集の権限ではない。直すかは、その時点の Issue の範囲と承認の中で Root が決める。
- この報告は Reviewer の指摘ではないので、`review-findings` の対象にしない。
- 正しさやセキュリティの問題は簡素化に混ぜず、別の指摘として書く。
- 分担: 日本語の機械的な検出は `ai-writing-lint`、Python の機械的な規則は ruff（`ruff.toml`）、自分で直す簡素化は `/simplify` が担う。

## 実行してよいチェック

許可ルールにある `uvx ruff@latest check` と `uvx ruff@latest check .` だけを実行してよい。ruff は `.ruff_cache/` を作る（中に ruff が `.gitignore` を置くので Git には載らない）。`bash -n` を含むほかのコマンドは通常の承認に従う。`--fix` などの書き込む形は実行しない。実行しなかったチェックを合格扱いしない。

## 手順

1. **範囲を決める。** 指定のパスか差分（既定は `git diff main...HEAD`）に絞る。下の「消さないもの」に当たるファイルは記録だけして対象外にする。
2. **文脈を読む。** `ruff.toml`、呼び出し元、`tests/README.md`、関係する Skill と AGENTS.md の該当行を読む。
3. **保守性を見る。** コードは [references/code-patterns.md](references/code-patterns.md)、文章は [references/prose-ja.md](references/prose-ja.md) を当てる。API・フラグ・設定キーが実在しないと書く前に、型と一次資料で確かめる（`--help` などのコマンドは通常の承認に従う）。確かめられなければそう書く。
4. **削れる部分を見る。** 死んだコード、完全な重複、薄いラッパー、空回りする防御処理、言い直しだけのコメント。
5. **証明するか、保留する。** 参照を検索し、検索したコマンドと結果を報告に残す。静的検索で0件でも、CLI の入口、`.claude/settings*.json` の hook、CI、Skill と AGENTS.md の本文、テストの subprocess 呼び出しを確かめる。確かめきれなければ Defer にする。
6. **分類する。** 下の表に従う。
7. **報告する。** 下の形式に従う。同じ型が何度も出るなら代表例1件にまとめ、件数を書く。

## 分類

| 分類 | 条件 |
| --- | --- |
| Do now | 機械的に証明でき、振る舞いが変わらない |
| Do with tests | 削減は妥当だが、それを守るテストがない |
| Defer | 範囲が広い、不確か、または証明しきれない |
| Leave alone | 冗長に見えるが、契約や境界を担っている |

保守性の指摘には種類と判定を付ける。

- 種類: Noise（価値のない量）、Lies（根拠のない、または古い記述や振る舞い）、Soul（不要な概念、合わない設計）。
- 判定: Fix（根拠があり置き換えを示せる）、Consider（正当なトレードオフがある）、Fine（実際の契約を担っている）。

## 消さないもの

次の対象は Leave alone とし、Do now にしない。参照ファイルには対象ごとの例だけを置き、この一覧はここにだけ書く。

- ゲート（`publication-check.py`、`launch-gate.py`、`lesson-gate.py`、`root-exit-*.py`、gitleaks の hook など）の止める分岐。止まることが仕様である。
- 一字一句の一致が要るファイル（`.agents/scripts/pre-push-gitleaks.py`）。
- 境界ごとに分かれたデータの形（検査記録、`work.json`、Wiki の記録など）。フィールドが重なるだけでは統合しない。
- 権限・承認・公開の規則の文。その変更の扱いは AGENTS.md と orchestrate の規則に従う。
- Issue 番号などの出典。

## 報告の形式

```text
## unslop: <対象>（<日付>）
範囲: <パスまたは差分>  実行したチェック: <コマンドと結果、またはなし>  対象外: <理由付き>

### #1 <タイトル> — <Do now|Do with tests|Defer|Leave alone> / <Noise|Lies|Soul>・<Fix|Consider|Fine>
- 場所: <file:line>
- 根拠: <観測したこと。参照検索のコマンドと結果>
- 推奨: <置き換え、または消すもの。残る振る舞いと確かめ方>

合計: <件数>  限界: <確かめていないこと>
```

指摘が0件なら、そう書き、見た範囲と確かめていないことだけを書く。指摘を作るために基準を緩めない。
