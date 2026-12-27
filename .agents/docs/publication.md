# 送信前 hook と外部公開前チェック

push の前に秘密を検査する Git の hook と、Issue・PR・コメントなどの外部書込みの前に入力を検査する `publication-check.py` の仕様です。守る規則は AGENTS.md の「外部公開前の秘匿情報確認」にあり、この文書はその仕組みの振る舞いと限界を書きます。

## Git の送信前 hook

Git 公式の [pre-push 仕様](https://git-scm.com/docs/githooks#_pre_push) に従い、通常の `git push` から自動実行する hook を導入します。Git が渡す送信 ref/OID を使うため、Root が範囲を手入力する必要はありません。Git 公式は hook 仕様を定め、秘密検出には別途 Gitleaks を使用しています。

```bash
python3 .agents/scripts/install-gitleaks-hook.py
python3 tests/test-gitleaks-hook.py
```

### 導入と更新

installer は、`git rev-parse --git-path hooks/pre-push` へ自己完結した実行可能なコピーを配置し、読み戻して検証します。次の場合は上書きしません。同じコピーなら、再実行は no-op です。

- `core.hooksPath` が既に設定済み
- 異なる hook が存在
- symlink や symlink の親ディレクトリなど

hook の更新は次のコマンドで行います。既定の remote は `origin` で、別の remote は `--upgrade --remote <name>` で指定します。

```bash
python3 .agents/scripts/install-gitleaks-hook.py --upgrade
```

置き換えるのは、次の2つを満たすときだけです。

- 新しいソースが、remote の既定 branch の版と完全一致する
- 既存 hook が、その既定 branch の履歴にある版と完全一致する

既定 branch は、remote 自身が HEAD として示す branch です。履歴にある版には、Issue #36 以前の `scripts/pre-push-gitleaks.py` を含みます。手元の `refs/remotes/<remote>/HEAD` が指す branch と OID は、`ls-remote --symref` で remote の HEAD と照合します。手元の symref の付け替えや `workflow.baseBranch` による上書きは受け付けません。

`--upgrade` で置き換わるのは merge 済みの hook だけです。通常の導入（`--upgrade` なし）は、既存 hook がない場合に手元のソースをそのまま入れます。置換直前に既存 hook を再照合し、`os.replace` で途切れず置換します。同一ユーザーの非協調的な同時変更を防ぐ OS の隔離ではありません。未知の hook・symlink・`core.hooksPath` 設定・既定 branch にない版は拒否します。更新後も実体一致を読み戻します。

コピーは branch 切替に依存せず、共通 Git directory を使う linked worktree 全体に適用されます。clone ごとに導入が必要です。新規 clone の送信元準備では上記 installer を実行し、成功と実行可能な hook の一致を確認してから push を許可します。リポジトリへの配置や CI 成功だけでは、hook は有効になりません。未導入 clone や受信側の制御は未検証であり、全送信者を保護したとは扱いません。

### 検査する範囲

新規 ref は到達可能な全 commit 履歴を、既存 ref は Git が通知する旧 OID から新 OID への追加履歴を検査します。旧 OID をローカルで解決できなければ、新 OID の履歴全体を検査します。次のものも対象です。

- 複数 ref、force push
- 途中で削除した内容、commit message
- 生の commit ヘッダー/mergetag
- merge 固有差分、annotated tag message

表示用の色付けや replace/graft を無効化して、元の object を検査します。次のものは拒否します。

- shallow clone（履歴未確認として扱う）
- commit へ解決できない tag
- binary patch/non-UTF8 など未対応入力
- submodule を含む index/送信履歴

submodule は、設定・CLI 両方の再帰 push を含めて拒否します。拒否するのは、親 hook では子の送信先を保護できないためです。ref の削除は新しい内容を送らないため、検査対象外です。

Gitleaks は組み込みルールを明示して使用し、repo/env 設定や ignore コメントでの抑制を受け付けません。scanner 不在・検出・異常・timeout は push 失敗とします。候補値・生の診断出力・認証情報を含む可能性のある remote URL は表示しません。テストは使い捨てのローカル bare repository で実際の push を行い、拒否時に受信 ref が変わらないことを確認します。実 Gitleaks による検証とは区別します。

### hook の限界

これはローカル hook です。`--no-verify` や設定変更による無効化は Git の機能として可能であり、サーバー側の強制ではありません。CI だけでは公開前の防止になりません。post-push CI を公開前の防止の代わりにしません。

PR/Issue 本文・コメントは Git を通らないため、次節の公開前チェックと Root の文脈確認が引き続き必要です。自動検出0件で、機密情報全般の不在は保証しません。

## 外部公開前チェック

`publication-check.py` は、外部書込み前の協調的な運用ゲートです。Gitleaks が必要です。Root は自動検査に先立ち、個人情報・顧客/社内情報・内部 URL/パス・LLM 会話やログの引用などを文脈確認します。自動検査は内容の安全性を証明しません。

1回のコマンドで入力を検査し、問題がなければ `--` のあとのコマンドを1回実行します（Issue #138）。例えば、投稿本文をファイルに固定してから、次のように実行します（既に投稿承認がある場合だけ）。

```bash
python3 .agents/scripts/publication-check.py --file /tmp/pr-body.md -- \
  gh pr edit https://github.com/owner/repo/pull/19 --body-file /tmp/pr-body.md
```

push は `--git-range origin/main..HEAD` を付けて、送信する正確な refspec を指定します。次のものを検査します。

- 全送信 commit・途中で削除した内容
- commit message・merge 固有差分
- 整形ログに現れない追加ヘッダー/mergetag

追加ヘッダー/mergetag は、raw commit object として検査します。

range は、両端を commit へ解決した `base..head` 形式だけを受け付けます。binary patch、NUL を含むファイル、UTF-8 でない入力は対応外として公開を停止します。画像・アーカイブなどは、専用の内容確認手順が必要です。`--file` は複数指定できます。

コマンドの引数も検査の対象です。secret を command 引数に含めず、認証は既存の安全な設定を使ってください。

### 止めるときと終了コード

scanner 失敗/不在・候補検出・検査中の入力の変更は、コマンドを実行せずに止めます。本文の扱いで止めたときは exit 3、ほかは exit 2 です。コマンドを実行したときは、その終了コードを返します。2や3もありえるので、止めたかどうかは標準エラーの `publication blocked` で見分けます。検査記録や状態は保存しません。秘密の候補値・本文・scanner の出力は表示しません。

次のものは自動保護しません。

- raw CLI による迂回
- 対象の列挙漏れ
- 検査後に別プロセスが入力を変更する競合
- 外部サービス側で生成されるログ

対象を固定し、単一 Root で操作し、送信後に実対象を読み戻します。自動検出0件を「秘匿情報なし」の保証にしません。モデルなしの動作検証は `python3 tests/test-publication-check.py` です。

### Issue・PR の本文とコメント（Issue #106、#136）

`publication-check.py` は、公開するコマンドの引数から本文のファイルを読み取ります。そして、そのファイルが gitleaks で検査した `--file` の入力に含まれることを確かめます。本文の判定は `.agents/scripts/pubtext.py` にまとめています。

`publication-check.py` と Claude Code の PreToolUse hook が、同じ判定を使います。hook は `.agents/scripts/publish-route-hook.py` です。textlint は実行しません（Issue #136）。文章の確認は `ai-writing-lint` の Skill で任意に行います。

本文を渡す次の引数が対象です。本文のファイルは `--file` に含めます。

| コマンド | 本文を渡す引数 |
|---|---|
| `gh issue` と `gh pr` の `create`・`new`・`edit`・`comment`、`pr review` | `--body-file`／`-F` |
| `close`・`reopen` | `--comment` |
| `gh api` | `-F <名前>=@<file>`（名前が `body` で終わるか `[body]` を含むもの） |

次のものは止めます（exit 3）。

- 引数に直接書いた本文（`-b`、`-f body=`）
- 標準入力
- `--editor`・`--web`・`--template`・`--fill` の類
- `--recover`
- `gh api --input`
- ファイルから読む GraphQL
- `resolveReviewThread` 以外の mutation
- 先頭が `gh` でないコマンド（`env gh`、`bash -c 'gh …'`）

この仕組みには次の限界があります。

- 協調的な仕組みで、意図的な迂回は防ぎません。
- Codex では hook が効きません。
- GitHub の MCP ツールなど、Bash 以外の書き込み経路は対象外です。
- `gh pr merge` の本文は対象外です。
- `gh release`・`gh gist`・`gh discussion` は対象外です。
- hook はシェルのすべての書き方を読み解けません。

`gh pr merge` の本文は、merge commit の message です。hook が読み解けない形のうち、`xargs`・`eval` などと hook 自体の異常は確認画面にします。

## 保護対象と人の確認（Issue #85、#138）

`.agents/config/publication-policy.json` は保護対象を列挙します。保護対象を変更した commit も、ローカルの承認なしに commit・push・PR 作成できます。人の確認は PR の merge に一本化しています（Issue #85）。公開前チェックは保護対象の変更を照合しません（Issue #138）。

`.agents/scripts/protected-changes.py` は、pull_request で保護対象に当たる変更ファイルの一覧を表示します。一覧は、base commit と PR 側の `publication-policy.json` の和集合です。CI で base commit の版を実行すれば、PR が一覧や script を書き換えても通知は消えません。

ただし pull_request では、workflow 定義自体は PR 側のものが使われます。workflow のディレクトリが保護対象に含まれなければ、PR が workflow を書き換えた場合の表示は信頼できません。

## 協調的な仕組みの限界

これらの hook とラッパーは、誤操作を防ぐ協調的な仕組みです。同じ主体による意図的な無効化、未導入 clone、raw API 投稿などを技術的に排除する保証はありません。Root 全面隔離や迂回不能を達成したとは扱いません。

AI が `gh pr merge` を実行しないことは、AGENTS.md の協調的な運用ルールで、技術的には強制されません。AI が作業中に保護対象を書き換えてその場で従うことや、導入済みの `.git/hooks/pre-push` を直接書き換えることは、以前の guard でも防げていませんでした。

Claude Code の project hook（`matcher: "Agent"` の委譲手段 hook）は、次を確認して初めて有効と扱います。workspace を信頼したうえで、`/hooks` で定義が読み込まれていることです。設定ファイルの配置だけでは、有効と報告しません。

`disableAllHooks` などのユーザー設定で無効化できる点は、AGENTS.md の受容済みリスクです。エラー/timeout が CLI 側で fail-open になる可能性もあります。native pre-push の拒否確認と、各 CLI 実機の拒否確認は分けます。グローバル設定は変更しません。

[Codex hook 仕様](https://learn.chatgpt.com/docs/hooks)
