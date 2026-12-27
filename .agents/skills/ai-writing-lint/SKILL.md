---
name: ai-writing-lint
description: Optional Root-only textlint check of Japanese text (preset-ai-writing and preset-ja-technical-writing). Use it when you want to check a PR or Issue body, a Wiki page, repository Markdown, a code comment or a commit message. Nothing requires it, and publication-check.py does not run it. Not for child agents. It grants no publish or commit authority.
---

# AI 文章の textlint 検査 — Root のみ・任意

日本語の文章に残りやすい、AI が書いたと分かる型を textlint で見つけて直す。SPEC: Issue #93。Issue・PR での必須化（Issue #106）は Issue #136 で外した。

## 使う場面

- 使うのは Root だけとする。子のエージェント（Reader、Reviewer、Writer）には読ませず、実行もさせない。
- 検査は任意とする。省いても指摘が出ても、commit と公開の条件は変わらない。公開前チェック（`publication-check.py`）は textlint を実行しない。
- 対象にしないものは、ユーザーへの会話の返答、子への task ファイル、英語だけの文章、Issue や PR のタイトルとする。
- この Skill を読んでも、commit と公開の権限は増えない。

## 設定

設定は `.agents/config/textlintrc.json` に置く。内容は ai-writing 1.7.0 の README の「推奨する組み合わせ」を基にする。

- `preset-ja-technical-writing` を有効にする。
- その `no-mix-dearu-desumasu` は、本文と箇条書きの両方にですます調を求める（Issue #141）。
- `@textlint-ja/preset-ai-writing` を有効にし、`ai-tech-writing-guideline` を `severity: "info"` にする。
- 自前の規則 `list-item-limits` を `.agents/tools/textlint/rules/` に置く（Issue #141）。

依存は `.agents/tools/textlint/` のロックファイルで固定する。版を変えるときは、ロックファイルを作り直す変更を PR で行い、人が merge の前に差分を確かめる。

## 文面のルール

2026-12-27 にユーザーが決めた（Issue #141）。

1. 1文は100字以内にする（`sentence-length` の既定）。
2. 超えるときは箇条書きを考える。1項目は40字以内、1つの箇条書きは8項目までにする。
3. それでも表せないときは、mermaid の図と文章を組み合わせる。

2と3は、人が読むファイル（README.md など）に当てる。AGENTS.md や Skill のようにエージェントが読む文書には当てず、図も使わない。

`list-item-limits` は2を数える。項目の字数は、項目の文とインラインのコードの字数とし、リンク先、コードブロック、入れ子の箇条書きは数えない。番号付きの箇条書きも数える。

## コマンド

```bash
python3 .agents/scripts/textlint-check.py <ファイル>...
```

1. Root の main の checkout（子の worktree ではない）の root で実行する。Claude Code では `.claude/settings.json` の許可ルールで、このコマンドを確認なしに実行させる（Issue #127）。スクリプトは一時ディレクトリにロックファイルから `npm ci --ignore-scripts` で textlint を入れて検査し、終わったら消す。textlint は空の `HOME` で動かす。リポジトリと Wiki の clone の中に `node_modules` は作らない。
2. 出力は指摘ごとに `<ファイル>:<行>:<ルール名> <メッセージ>` の1行。指摘があってもなくても exit 0、ないファイルは exit 2。次のときは理由を出して exit 3 にする。
   - `not-main-worktree`／`uncommitted-changes`: main の checkout でない、またはスクリプト・ロックファイル・設定に commit していない変更がある。許可ルールで動くものを、子の worktree や手元の変更で変えさせないため。
   - `install-failed`／`textlint-error`: 入れられない、または textlint の結果が読めない。
   - `not-checked: <ファイル>`: textlint が扱わない拡張子（`.json` など）で、検査されなかった。
3. 既存のファイルは丸ごと渡し、変えた行（`git diff -U0 HEAD` の `+` 側）から始まる指摘だけを扱う。Issue・PR の本文やコメントは `.md` のファイルに書いてから渡す。
4. Codex は `.claude/settings.json` を読まないので、この許可は効かない（Codex での扱いは確かめていない）。手で `npm ci` を実行するとき（このスクリプトを使わないとき）は、AGENTS.md の承認の規定のとおり承認を得る。

## 指摘の扱い

textlint の指摘は Reviewer の指摘ではない。`review-findings` は読まない。

1. 項目はルール名（出力の3つ目の欄）で分ける。textlint 15.8.0 では `ai-tech-writing-guideline` の `severity: "info"` が効かないため。
2. `ai-tech-writing-guideline` は提案として扱い、理由を書かずに見送ってよい。
3. `list-item-limits` の指摘は、人が読むファイルでだけ扱い、ほかのファイルでは理由を書かずに見送ってよい。
4. ほかの指摘は、直すか、理由を1行で示して見送る。コードの識別子、引用、行番号の参照、誤検知、分けられない表の行やコマンドの `sentence-length` は見送ってよい。
5. 公開する文や commit には textlint の出力を貼らない。指摘が0件でも、文章の質を確かめたとは報告しない。
