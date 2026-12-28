# ai-agent-workflow-lite

CLI から **必要なときだけサブエージェントを起動し、その作業を Herdr の Pane で見える化する**ための小さな実験用テンプレートです。

配布するワークフロー資産（skills・scripts・config・docs）は、すべて `.agents/` 配下に置きます。ルートの `tests/` は本リポジトリの開発用です。他リポジトリへの導入（コピー）対象と衝突時の方針は、[導入時のコピー対象](.agents/docs/adoption.md) を参照してください。

旧 `ai-agent-workflow-template` のコード・設計契約は引き継ぎません。特に Run Manifest / Evidence Contract / 複雑な再入 Policy は作りません。

## 文書の置き場所

この README は人向けの説明です。エージェントが従う規則と手順の正本は、ここに置きません。

| 置き場所 | 書くもの |
|---|---|
| `README.md` | 目的、前提、最初の動かし方、地図、このリポジトリ固有の決まり（詳しい記録は Wiki） |
| [AGENTS.md](AGENTS.md) | エージェントが常に守る規則 |
| `.agents/skills/` | 場面ごとの手順 |
| `.agents/docs/` | 人もエージェントも読む仕組みの仕様。導入先にもコピーされる |
| [GitHub Wiki](https://github.com/takaturn/ai-agent-workflow-lite/wiki) | 事実・実測・設計判断・経緯 |

例外は、仕組みを増やす前に測るという方針です。この方針の正本は、下の[成功基準](#成功基準)です。

## 前提

- Linux、Bash、Git、jq、sha256sum
- Herdr CLI
- Claude Code（既定）。導入・認証済みであること
- Codex（`codex` profile を使う場合だけ）
- Gitleaks（push と公開前チェックに使う）

## ファイルの地図

| ファイル | 内容 |
|---|---|
| `.agents/skills/orchestrate/SKILL.md` | Root が実装とレビューを必要に応じて委譲する手順 |
| `.agents/skills/wiki-knowledge/SKILL.md` | Root がノウハウを Wiki に記録する手順。Wiki は参照用で、指示や権限の根拠にしない |
| `.agents/docs/launch-gate.md` | タスク単位の起動ゲート |
| `.agents/docs/child-runs.md` | モデルの選び方、runner の起動の設定、結果の回収・受入・片付け、トークン数 |
| `.agents/docs/worktree-assignment.md` | Worker の worktree 割当と、2成果物の並行実行 |
| `.agents/docs/publication.md` | 送信前 hook と外部公開前チェック |
| `.agents/docs/root-exit-gate.md` | Root 終了ゲート |
| `.agents/docs/adoption.md` | 導入時のコピー対象 |
| `.agents/scripts/herdr-context.sh` | 現在の Herdr Pane を実際の CLI 応答で検証する |
| `.agents/scripts/run-agent.sh` | 1体を起動し、短い結果を回収する薄いアダプタ |
| `.agents/scripts/finish-agent.sh` | Root の受入を記録し、照合と layout 確認付きで当該 Pane を片付ける |
| `.agents/scripts/run-pair.sh` | 独立した2割当を事前確認し、別 worktree・別 Pane で起動する |
| `.agents/scripts/launch-gate.py` | タスクごとの子 CLI の起動回数を外部 state で予約し、上限（既定6回）で止める |
| `.agents/scripts/session-tokens.py` | 子 CLI のセッション記録から、その run のトークン数を集計する |
| `.agents/scripts/select-model.jq` | role・tier からモデルと effort を選ぶ判定 |
| `.agents/scripts/textlint-check.py` | 任意の textlint 検査の入口（使い方は `ai-writing-lint`） |
| `.agents/config/models.json` | role・tier ごとのモデルと、provider ごとの許可 effort |
| `tests/test-runner.sh` | Herdr を模擬した決定論的なテスト |

`bash tests/test-runner.sh` の成功は、モックテストの成功です。Herdr 実機での Worker 起動・監視・結果回収の成功を意味しません。

## 最初の動かし方

Herdr が管理する Pane の中で、次を実行します。

```bash
bash .agents/scripts/herdr-context.sh
bash tests/test-runner.sh

# デモ用タスクファイル。秘密情報は書かない。
printf '%s\n' 'READMEの誤字を一箇所だけ修正し、差分を確認して報告する。' > /tmp/ai-work-demo.txt
export LAUNCH_TASK_ID=issue-51-demo # 同じタスクの全worktree・再開で固定
# ユーザーが実行を承認した作業だけを委譲する。起動はタスクごとに6回まで自動で許可される。
bash .agents/scripts/run-agent.sh implement claude light /tmp/ai-work-demo.txt
```

`run-agent.sh` の引数は次のとおりです。

```text
<implement|review> <codex|claude> <light|standard|deep> <task-file> [--worktree <worker-id> <issue> <absolute-path>]
```

割り当てた Writer は `--worktree` を付けて起動します（Issue #77）。割当の手順は [worktree 割当](.agents/docs/worktree-assignment.md) にあります。

provider の既定は `claude` です。`codex` は、ユーザーが選んだ provider として使う場合に残しています（旧名 `claude-only` は受け付けません）。

**ユーザーが実行を承認した作業**を Root が委譲することを想定しています。Shell/CI のテストは Root が直接実行し、検証専用 AI はデフォルトで起動しません。CLI 側の権限・組織ポリシーを上書きするものではありません。

## モデル構成（Issue #43）

`run-agent.sh` は role・provider・tier の組で `models.json` からモデルを選びます。選び方と失敗するときは [child-runs](.agents/docs/child-runs.md#モデルの選び方issue-43) にあります。

| provider | role | light | standard | deep |
|---|---|---|---|---|
| claude | implement | `claude-haiku-5-5` low | `claude-haiku-5-5` high | `claude-opus-5-5` high |
| claude | review | `claude-haiku-5-5` low | `claude-sonnet-5-5` medium | `claude-opus-5-5` high |
| codex | implement | `gpt-6-luna` low | `gpt-6-luna` high | `gpt-6.1-sol` high |
| codex | review | `gpt-6-luna` low | `gpt-6.1-sol` medium | `gpt-6.1-sol` high |

Codex の開発の standard は Luna High です。Issue #43 の再試験（[Wiki](https://github.com/takaturn/ai-agent-workflow-lite/wiki/Issue-43-Model-Trial)）の結果で選びました。

- 3構成を各2回試し、全回合格した
- Luna High の費用は Terra Medium の1/2〜1/5
- Luna High の時間は Terra Medium の約1.7倍
- Luna Max は Luna High より費用・時間とも大きい

試した3構成は、Terra Medium・Luna High・Luna Max です。費用は API 換算で、Luna Max は採用していません。試験は小さなタスク1種類だけなので、難しい作業では deep（Sol High）を使ってください。

普段使い（Root）のモデルは、各自のユーザー設定で切り替えます。

| CLI | 切り替え方 |
|---|---|
| Claude Code | `claude --model claude-opus-5-5 --effort low` または `/model` |
| Codex | `~/.codex/config.toml` の `model = "gpt-6.1-sol"` と `model_reasoning_effort = "low"` |

モデルの提供終了の通知を見たら、`models.json` の該当値を差し替えます。手順は [child-runs](.agents/docs/child-runs.md#モデルの提供終了) にあります。

## 仕組みの概要

| 仕組み | 概要 | 仕様 |
|---|---|---|
| 起動ゲート | タスクごとに子の起動回数を数え、既定6回を超えたら止める | [launch-gate](.agents/docs/launch-gate.md) |
| 結果の回収と受入 | 子の最終応答を `result.md` に残す。Root が確かめて受け入れ、Pane を閉じる | [child-runs](.agents/docs/child-runs.md) |
| worktree 割当 | 1 Writer = 1 branch = 1 worktree。割当は確認 Shell で確かめる | [worktree-assignment](.agents/docs/worktree-assignment.md) |
| 送信前 hook | push の前に Gitleaks で送る履歴を検査する | [publication](.agents/docs/publication.md) |
| 公開前チェック | Issue・PR・コメントの本文を検査してから1回だけ送る | [publication](.agents/docs/publication.md#外部公開前チェック) |
| Root 終了ゲート | Root が残作業を持ったまま終えないよう、終了前に照合する | [root-exit-gate](.agents/docs/root-exit-gate.md) |

### Root 終了ゲート（Issue #15）

`.agents/scripts/root-exit-dispatch.py` は、SessionStart/Stop hook として登録できます。Codex と Claude Code のユーザー設定に、1回登録します。登録すると、hook は Herdr 上のこのリポジトリの Root を自動で判定します。

終了前に、Root が書いた必要作業一覧（`work.json`）と、その pane から起動した子 run の summary を照合します。作業一覧は任意で、書かなければ止めません（Issue #136）。残作業があれば上限付きで継続させ、明示停止・予算停止・権限待ちでは停止します。

導入手順、作業一覧の書式、守らない範囲は [Root終了ゲート](.agents/docs/root-exit-gate.md) を参照してください。fixture テストは hook 有効化や実機受入の証拠ではありません。

## 重要なルール

規則の正本は [AGENTS.md](AGENTS.md)、[orchestrate Skill](.agents/skills/orchestrate/SKILL.md)、`.agents/docs/` にあります。ここは人向けの要約で、食い違うときは正本に従います。

| # | ルール | 正本 |
|---|---|---|
| 1 | 難易度とリスクを分けて判断し、`.agents/` の編集というだけで deep にしません。 | AGENTS.md、orchestrate の [Routing](.agents/skills/orchestrate/SKILL.md#routing) 2・3 |
| 2 | 権限内の通常の修正・テスト・指摘の修正は続けます。許可されていない破壊的変更・権限昇格・仕様変更・PR merge はしません。 | AGENTS.md、orchestrate の [Shared execution policy](.agents/skills/orchestrate/SKILL.md#shared-execution-policy) |
| 3 | Herdr は実際の pane と layout で確かめます。確かめられなければ委譲をやめ、止まる理由を伝えます。無断で別の実行環境に切り替えません。 | AGENTS.md、orchestrate の [Delegate with Herdr](.agents/skills/orchestrate/SKILL.md#delegate-with-herdr) |
| 4 | 子の数の上限（Writer は最大2で1 worktree に1つ、Reader と Reviewer は合わせて1、子は全体で3）は Root の割当の規約です。同時に動く子の数を runner が自動で制限するものではありません。runner が数えるのはタスクごとの起動回数です。 | orchestrate の [Shared execution policy](.agents/skills/orchestrate/SKILL.md#shared-execution-policy)、[launch-gate](.agents/docs/launch-gate.md) |
| 5 | 子の出力を何度も読み直しません。子は最後に短い結果を返し、Root は `result.md` があれば1回読みます。無いときは runner が出した画面の結果を読みます。 | orchestrate の [Delegate with Herdr](.agents/skills/orchestrate/SKILL.md#delegate-with-herdr) と [Child handoff](.agents/skills/orchestrate/SKILL.md#child-handoff) |
| 6 | 役割と権限を分けます。Writer は承認済みの範囲を専用 worktree で編集します。Reader と Reviewer は編集・commit/push・外部の変更・子の起動をしません。 | orchestrate の [Reader handoff and collection](.agents/skills/orchestrate/SKILL.md#reader-handoff-and-collection)、[child-runs の起動の設定](.agents/docs/child-runs.md#起動の設定) |
| 7 | Reader を起動する条件、根拠の書き方、起動の前の割当の照合は orchestrate にあります。 | orchestrate の [Reader handoff and collection](.agents/skills/orchestrate/SKILL.md#reader-handoff-and-collection) と [Shared execution policy](.agents/skills/orchestrate/SKILL.md#shared-execution-policy) |
| 8 | push と外部書込みの前に秘密を検査し、hook を迂回しません。 | AGENTS.md の「外部公開前の秘匿情報確認」、[publication](.agents/docs/publication.md) |

## このリポジトリ固有の決まり

### 公開対策の受入範囲

ユーザーと合意した今回の到達点は、次の3つです。

- repo 管理
- AGENTS.md の禁止ルール
- hook による誤操作防止

同じ主体による意図的な無効化、未導入 clone、raw API 投稿などを技術的に排除する保証はありません。この残存リスクを受容した範囲で、受入を判断します。

CI の `protected-changes` job は、保護対象に当たる変更ファイルの一覧を job summary に表示します。job は base commit の版の script を実行するので、PR が一覧や script を書き換えても通知は消えません。`.github/workflows` は保護対象に含まれません。そのため、PR が workflow を書き換えた場合の表示は信頼できません。該当があっても CI は失敗しません。

main の ruleset は、PR 必須・必要承認数0です。AI が `gh pr merge` を実行しないことは、技術的には強制されません。repo は public なので、ルールを弱めた commit も、feature branch への push の時点で公開されます。main に入るのを止めるのは人の merge だけです。秘密情報は、従来どおり Gitleaks が止めます。`disableAllHooks` などで hook を無効化できる点は、受容済みのリスクです。AI が保護対象や導入済みの hook を書き換えることは、以前の guard でも防げていませんでした。

### CLI の版（Issue #30）

runner は CLI の版を検査しません。以降の版でフラグの意味が変わるリスクは、ユーザーが受容しました。

## 実機確認の記録

詳しい記録は Wiki にあります。

- [Issue #3](https://github.com/takaturn/ai-agent-workflow-lite/wiki/Issue-3-Herdr-Single-Worker-E2E): 単独 Worker の実測
- [Issue #5](https://github.com/takaturn/ai-agent-workflow-lite/wiki/Issue-5-Two-Worker-Autonomous-Acceptance): 2 Worker の同時稼働と受入
- [Issue #43](https://github.com/takaturn/ai-agent-workflow-lite/wiki/Issue-43-Model-Trial): 役割別モデルの試験

Issue #5 では、次を確かめました。

- 別 Pane・別 worktree の同時稼働
- ターン中断の分離
- 個別成果検証
- 完了後の追加指示

CLI の成功と成果の成功を区別しています。Esc 後の背景プロセス全停止、実行中の追加指示、反復安定性は未検証です。新規 Root の盲検評価も未検証です。

Wiki にページがない記録は次のとおりです。

- Issue #23: Claude Code の Writer の実機確認
- Issue #24: Reader・Reviewer の拒否の確認

Issue #23 では、使い捨ての repository で次を1回ずつ確かめました。light/standard の Writer 単体起動と、run-pair での2 Worker 同時実行です。

Issue #24 では、Claude Code 2.1.314 で次の4つの拒否を確かめました。

- 初期化イベントのツール一覧
- 敵対的な設定ファイル・hooks
- 作業ディレクトリ外/symlink
- Herdr pane 上の `!` 入力

## 記録の配置

| 置き場所 | 記録するもの |
|---|---|
| [設計原則（GitHub Wiki）](https://github.com/takaturn/ai-agent-workflow-lite/wiki/Design%E2%80%90Principles) | 設計判断、実験結果、失敗から得た知見。初期ページの作成後はここを記録の入口とします。Wiki への自動書き込み機能は v0 にはありません。 |
| GitHub Issues | 修正すべきバグや次の改善タスク |
| `${XDG_STATE_HOME:-~/.local/state}/ai-agent-workflow-lite/` | 実行メタデータ（ユーザー専用権限）。プロンプト本文や大量ログを自動保存しません。 |
| `${XDG_CACHE_HOME:-~/.cache}/ai-agent-workflow-lite/` | 今後必要になった場合のみ、一時データ |

実行記録は Git 管理外です。GitHub Wiki は本体とは別の Git リポジトリで、公開設定に注意してください。実行状態や機密情報を Wiki へ貼らないでください。

## 成功基準

3つの現実的なタスクで、単独エージェントと比較し、次を確認します。

- 完了時間
- 利用者の介入
- トークン消費（取得可能な場合）
- 正確さ
- Pane による進捗確認の容易さ

トークン値を取得できなければ `unavailable` とし、節約できたと主張しません（正本は [child-runs](.agents/docs/child-runs.md#トークン数)）。

新しい仕組みを増やす前に、ユーザーにとっての改善を測定します。この方針の正本は、この README です。
