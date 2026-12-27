# Worker の worktree 割当と2成果物の並行実行

Writer に branch と worktree を割り当てる手順と、独立した2成果物を `run-pair.sh` で並行実行する仕様です。orchestrate Skill の割当の手順は、この文書を指します。

## 原則（Issue #4）

原則は **1 Writer = 1 branch = 1 worktree** です。1つの Issue で2 Writer を並べる場合も、branch と worktree は Writer ごとに分けます。PR への統合は、Root が各差分を検証してから行います。

Root が割当を直列で準備し、Worker ID・Issue・branch・絶対パスの対応をタスクに明記します。これは Git の編集分離であり、他のディレクトリへのアクセスを禁止する sandbox ではありません。

## 割当の手順

新規割当の例です。リポジトリ内から実行します。

```bash
git status --porcelain --untracked-files=all --ignored=matching
git worktree list --porcelain
git branch --list feature/issue4 'feature/issue4-*'
# 上記を確認し、汚れ・既存branch・既存割当があれば停止して調査する。
# 存在する親ディレクトリの絶対パスを指定する。リポジトリ外を推奨。
git worktree add -b feature/issue4-worker-a /absolute/worker-root/issue-4-worker-a HEAD
bash .agents/scripts/check-worker-worktree.sh worker-a 4 /absolute/worker-root/issue-4-worker-a
# 同じIssueの2つ目のWriterは別のWorker ID・branch・worktreeで作る。
git worktree add -b feature/issue4-worker-b /absolute/worker-root/issue-4-worker-b HEAD
bash .agents/scripts/check-worker-worktree.sh worker-b 4 /absolute/worker-root/issue-4-worker-b
```

確認 Shell は読取専用で、成功時に `Worker ID<TAB>Issue<TAB>branch<TAB>絶対パス` を返します。受け付ける worktree の形は次の3つです。

| 形 | ディレクトリ | branch |
|---|---|---|
| 通常 | `issue-<N>-<worker-id>` | `feature/issue<N>-<worker-id>`（新しい形）または `feature/issue<N>`（従来の形） |
| herdr の worktree | 本体の checkout の `.herdr/worktrees/feature-issue<N>-<worker-id>` | `feature/issue<N>-<worker-id>` |
| `claude -w <任意の名前>` の worktree | 本体の checkout の `.claude/worktrees/` の直下 | `feature/issue<N>-<worker-id>`。作成後に `git -C <path> branch -m feature/issue<N>-<worker-id>` で branch 名を変える |

herdr と claude の形では、従来の形 `feature/issue<N>` を受け付けません。`codex --worktree` の worktree は detached HEAD なので割り当てられません（Issue #77）。herdr・claude の形は、Git の共通ディレクトリが本体の checkout の `.git` である場合だけ判定します。bare・`--separate-git-dir` の repository では拒否します。この2つの形の worktree は本体の checkout の中にあります。そのため、Claude Code の子が本体側の `CLAUDE.md` や設定も読み込む可能性があります（未確認）。

### 確認 Shell が判定すること

branch は、引数の Issue と Worker ID から組み立てた2つの名前との完全一致で判定します。branch 名から Issue や Worker ID は読み取りません（`feature/issue4-3-x` と `feature/issue43-x` の取り違えを防ぐため）。同じ Issue で両方の形が並んでもよいですが、branch は別にします。

従来の形 `feature/issue<N>` は branch 名に Worker ID を含みません。そのため確認 Shell は、その branch を使っていたのがどの Worker かを確かめません。`feature/` 以外の branch は受け付けません。ID は英数字・ハイフン・アンダースコア、Issue は先頭ゼロなしの正整数です。パスは実体の絶対パスへ解決されます。

確認 Shell は対象リポジトリ内（既存の linked worktree 内も可）から実行します。呼出元と割当先の実体 common Git directory が一致しなければ拒否します。HEAD は実在する commit へ解決できる必要があり、unborn branch は拒否します。無視対象の生成物・キャッシュも割当前の汚れとして検出し、削除せず停止します。

次のものは拒否します。

- 存在しないパス
- worktree ルート以外
- 命名/branch 不一致
- detached HEAD
- 未追跡ファイルを含む汚れ

### Root が守ること

Root は全割当の出力を比較します。そして、**Issue は重複してよい。Worker ID・branch・worktree の実体パスは重複してはいけない**ことを、既存の稼働中割当とも照合します。

このShell単体は稼働中 Worker の台帳ではなく、同じ割当を2プロセスへ渡すことまでは検出しません。Git の branch チェックも、同一 worktree 内の複数 Writer を防ぎません。確認と起動を別の Root から同時に行わないでください。

既存 branch には `-b` が失敗し、別 worktree で checkout 済みの branch は Git が拒否します。`-B` / `--force` / reset / 自動 stash で回避しません。再開時は新規作成せず、Root が既存割当と差分を確認してから判断します。作業開始後の汚れは正常なので、確認 Shell は新規割当前のゲートとして使います。

Worker へのタスクには、次の指示を含めます。

- 指定した絶対 worktree パスだけで編集する
- 他 Worker のパスで操作しない
- branch 切替と worktree 削除をしない
- 共有 Git 設定変更と merge をしない

起動先の cwd も確認してください。

## 独立した2成果物の並行実行（Issue #5）

Root は AGENTS.md から orchestrate Skill を自動適用し、独立した複数成果物では最大2 Worker への委譲を第一候補にします。次の競合を確認し、解消できなければ理由を一文で示して逐次実行します。

- 先行成果への依存
- 同一ファイル/共有状態
- CI/認証/外部サービスの競合

軽微な修正のためだけに Worker を増やしません。

Root が上記の手順で2割当を直列準備し、既存稼働割当との重複も照合したあと、次を実行します。

```bash
LAUNCH_TASK_ID=issue-51-52 bash .agents/scripts/run-pair.sh claude worker-a 51 /absolute/issue-51-worker-a light /absolute/task-a.txt worker-b 52 /absolute/issue-52-worker-b light /absolute/task-b.txt
bash tests/test-pair.sh
```

51/52 は使用例です。実際の Issue・branch・worktree に置き換えます。引数は profile の後に、Worker ID・Issue・絶対 worktree・tier・task を2組並べます。

2組は同じ Issue でもよいです。Worker ID・branch・worktree の実体パスのどれか1つでも同じなら、`duplicate assignment` で拒否します。両方を起動前に検査し、既存 run-agent.sh を各 cwd から並行実行します。

出力は Worker/Issue 接頭辞付きです。起動応答の Pane ID・agent 名・外部 summary との対応を追跡できます。Root は同じ ID で状態と短い出力を読み、各差分と focused tests を検証します。

一方が失敗しても他方を待ち、全体は非 zero で終了します。自動再投入・peer 停止・worktree 削除・merge はしません。成功 Pane は、Root 受入後に identity/cwd/完了状態を再確認して閉じ、layout で確認します。失敗 Pane は診断用に残します。同時に別 Root から割当・起動しないでください。この Shell は全稼働 Writer の台帳ではありません。

### テストと実環境での確認

test-pair.sh は、模擬 runner で次を確認するもので、実 AI 並行稼働の証拠ではありません。

- 時間的重なり
- 結果識別
- 失敗分離
- 重複拒否

```bash
bash tests/test-worktree.sh
```

テストは一時 Git リポジトリで2つの worktree を作成し、次を確認します。

- 割当拒否
- 別ファイルの差分と branch・worktree 一覧
- 片方の失敗後に他方が commit できること

テスト自身が作った一時領域だけを、終了時に削除します。実運用の停止/失敗では worktree と branch を残し、自動 cleanup や merge はしません。

実環境では次を確認します。

- 起動直前の cwd/branch/割当対応
- 両 Worker の差分
- `git worktree list --porcelain`
- 片方を中断した後の他方の継続
- 他方のファイルが混入しないこと

Esc 後の背景プロセス全停止、実行中の追加指示、反復安定性は未検証です。
