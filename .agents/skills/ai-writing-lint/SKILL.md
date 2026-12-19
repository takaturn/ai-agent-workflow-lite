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

設定は `.agents/config/textlintrc.json` に置く。内容は ai-writing 1.7.0 の README の「推奨する組み合わせ」と同じにする。

- `preset-ja-technical-writing` を有効にする。
- `@textlint-ja/preset-ai-writing` を有効にし、`ai-tech-writing-guideline` を `severity: "info"` にする。

依存は `.agents/tools/textlint/` のロックファイルで固定する。版を変えるときは、ロックファイルを作り直す変更を PR で行い、人が merge の前に差分を確かめる。

## コマンド

```bash
cp <リポジトリ>/.agents/tools/textlint/package.json <リポジトリ>/.agents/tools/textlint/package-lock.json <作業ディレクトリ>/
cp <写し>.md <作業ディレクトリ>/
cd <作業ディレクトリ>
npm ci --ignore-scripts
./node_modules/.bin/textlint --config <リポジトリ>/.agents/config/textlintrc.json -f json -o <作業ディレクトリ>/textlint-result.json <作業ディレクトリ>/<写し>.md
```

1. 作業ディレクトリは、リポジトリと Wiki の clone の外に `mktemp -d` で作る。終わったら、その作業ディレクトリごと消す。`node_modules` はリポジトリと Wiki の clone の中に作らない。
2. 検査するのは写しで、拡張子 `.md` にする。既存のファイルは丸ごと写し、変えた行（`git diff -U0 HEAD` の `+` 側）から始まる指摘だけを扱う。
3. `npm ci` は npm registry から取得したコードをローカルで動かす。外部へのアクセスなので、AGENTS.md の承認の規定のとおり、承認を得てから実行する。
4. `-f json -o` を付けると、指摘があっても exit 0 になり、設定の誤りと区別できる。

## 指摘の扱い

textlint の指摘は Reviewer の指摘ではない。`review-findings` は読まない。

1. 項目はルール名（`ruleId` の最後の `/` の後ろ）で分ける。textlint 15.8.0 では `ai-tech-writing-guideline` の `severity: "info"` が効かないため。
2. `ai-tech-writing-guideline` は提案として扱い、理由を書かずに見送ってよい。
3. ほかの指摘は、直すか、理由を1行で示して見送る。コードの識別子、引用、行番号の参照、誤検知、分けられない表の行やコマンドの `sentence-length` は見送ってよい。
4. 公開する文や commit には textlint の出力を貼らない。指摘が0件でも、文章の質を確かめたとは報告しない。
