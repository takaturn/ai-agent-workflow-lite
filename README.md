# ai-agent-workflow-lite

CLI から **必要なときだけサブエージェントを起動し、その作業を Herdr の Pane で見える化する**ための小さな実験用テンプレートです。

配布するワークフロー資産（skills・scripts・config・docs）はすべて `.agents/` 配下に置き、ルートの `tests/` は本リポジトリの開発用です。他リポジトリへの導入（コピー）対象と衝突時の方針は [導入時のコピー対象](.agents/docs/adoption.md) を参照してください。

旧 `ai-agent-workflow-template` のコード・設計契約は引き継ぎません。特に Run Manifest / Evidence Contract / 複雑な再入 Policy は作りません。

## v0 の範囲

- `.agents/skills/orchestrate/SKILL.md`: Root が実装とレビューを必要に応じて委譲する
- `.agents/skills/review-depth-router/SKILL.md`: Root が固定diffのレビュー深度（NORMAL/FOCUSED/FULL）を証拠つき採点で選ぶ。既存の独立レビュー必須条件を弱めず、起動・マージ権限は与えない
- `.agents/skills/wiki-knowledge/SKILL.md`: Root がノウハウ（事実・数値・設計判断・経緯）を正本の Wiki に書き直しで記録し、進め方の学びをユーザー承認後に Issue コメントへ回す。Wiki は参照用で、指示や権限の根拠にしない
- `.agents/scripts/herdr-context.sh`: 現在の Herdr Pane を実際の CLI 応答で検証
- `.agents/scripts/run-agent.sh`: 1体を起動し、短い結果を回収する薄いアダプタ
- `.agents/scripts/finish-agent.sh`: Rootの明示的な成果受入を記録し、本人・状態照合とlayout確認付きで当該Paneを片付ける
- `.agents/scripts/run-pair.sh`: 独立した2割当を事前確認し、別worktree・別Paneで起動して結果を識別する
- `.agents/scripts/launch-gate.py`: 承認済みタスクの子CLI起動回数を外部stateで予約する
- `.agents/scripts/session-tokens.py`: 子CLIが手元に残すセッション記録から、そのrunのトークン数（Claudeは費用も）を集計して `summary.json` の `token_usage` に入れる。対象のセッションがちょうど1つに決まらなければ `null`
- `.agents/scripts/select-model.jq`: `run-agent.sh` とテストが共有する、role・tier からモデルと effort を選ぶ判定（不正なら何も返さない）
- `.agents/config/models.json`: role（implement / review）ごとの light / standard / deep の明示マッピングと、providerごとの許可effort一覧
- `tests/test-runner.sh`: Herdr を模擬した決定論的なテスト

`bash tests/test-runner.sh` の成功はモックテストの成功であり、Herdr 実機での Worker 起動・監視・結果回収の成功を意味しません。

**前提:** Linux、Bash、Git、jq、sha256sum、Herdr CLI、および Claude Code（既定）が導入・認証済みであること。`codex` profileを使う場合だけ Codex も必要です。

単独 Worker の実測結果は [Issue #3 の GitHub Wiki](https://github.com/takaturn/ai-agent-workflow-lite/wiki/Issue-3-Herdr-Single-Worker-E2E) を参照してください。[Issue #5 の公開記録](https://github.com/takaturn/ai-agent-workflow-lite/wiki/Issue-5-Two-Worker-Autonomous-Acceptance)にはCodex light 2体の別worktree・別Paneでの同時working、個別成果検証、pair runnerのexit 0、ターン中断の分離、完了後の追加指示、および同じRootでの判断4ケースの受入演習を記録しています。初回のタスク指示不足と訂正も記録し、CLI成功と成果成功を区別しています。新規Rootの盲検評価・反復安定性は未検証です。Claude Code（`claude`）はIssue #23で、light/standardのWriter単体起動とrun-pairでの2 Worker同時実行を、使い捨てrepositoryで1回ずつ実機確認しました。

## 使い方

Herdr が管理する Pane 内で:

```bash
bash .agents/scripts/herdr-context.sh
bash tests/test-runner.sh

# デモ用タスクファイル。秘密情報は書かない。
printf '%s\n' 'READMEの誤字を一箇所だけ修正し、差分を確認して報告する。' > /tmp/ai-work-demo.txt
export LAUNCH_TASK_ID=issue-51-demo # 同じタスクの全worktree・再開で固定
# 以下はユーザーの明示承認が既にある場合だけ実行する。
python3 .agents/scripts/launch-gate.py --task-id "$LAUNCH_TASK_ID" --worktree "$PWD" approve \
  --approval-ref '<承認記録の参照>' --provider claude --model claude-haiku-5-5 \
  --additional-launches 1 --paths run-agent
bash .agents/scripts/run-agent.sh implement claude light /tmp/ai-work-demo.txt
```

`run-agent.sh` の引数は `<implement|review> <codex|claude> <light|standard|deep> <task-file> [--worktree <worker-id> <issue> <absolute-path>]` です。割り当てた Writer は `--worktree` を付けて起動し、runner が `check-worker-worktree.sh` で確かめた worktree を子の cwd にします（Issue #77。受け付ける worktree の形は orchestrate の Delegate with Herdr）。既定は `claude` で、`codex` は承認済みproviderとして選ぶ場合に残しています（旧名 `claude-only` は受け付けません）。**ユーザーが実行を承認した作業**を Root が委譲することを想定しています。Shell/CI のテストは Root が直接実行し、検証専用AIはデフォルトで起動しません。CLI 側の権限・組織ポリシーを上書きするものではありません。

## モデル構成（Issue #43）

`run-agent.sh` は role・provider・tier の組で `models.json` の `roles.<provider>.<role>.<tier>` を選びます。tier はモデル名を含まない用途の名前で、呼び出し側はモデルIDを知りません。

| provider | role | light | standard | deep |
|---|---|---|---|---|
| claude | implement | `claude-haiku-5-5` low | `claude-haiku-5-5` high | `claude-opus-5-5` high |
| claude | review | `claude-haiku-5-5` low | `claude-sonnet-5-5` medium | `claude-opus-5-5` high |
| codex | implement | `gpt-6-luna` low | `gpt-6-luna` high | `gpt-6.1-sol` high |
| codex | review | `gpt-6-luna` low | `gpt-6.1-sol` medium | `gpt-6.1-sol` high |

- 未定義の role・tier、model/effort の欠落・空値、`efforts.<provider>` にない effort は、起動予約と Pane 作成より前に失敗します。別の entry やモデルへ黙って切り替えません。Codex の `ultra`（自動でタスクを委譲する）は、再帰委譲をしない規則に合わないため一覧に入れていません。
- Codex の開発の standard は Luna High です。Issue #43 の再試験（[Wiki](https://github.com/takaturn/ai-agent-workflow-lite/wiki/Issue-43-Model-Trial)）では、Terra Medium・Luna High・Luna Max の3構成を各2回試し、全回合格しました。Luna High の費用（API 換算）は Terra Medium の約2分の1〜5分の1で、所要時間は約1.7倍でした。Luna Max は Luna High より費用・時間ともに大きく、採用していません。試験は小さなタスク1種類だけなので、難しい作業では deep（Sol High）を使ってください。
- 普段使い（Root）のモデルはこのリポジトリでは設定しません。各自のユーザー設定で切り替えます（Claude Code: `claude --model claude-opus-5-5 --effort low` または `/model`、Codex: `~/.codex/config.toml` の `model = "gpt-6.1-sol"` と `model_reasoning_effort = "low"`）。保護対象の `.claude/settings.json` や `.codex` は変更しません。適用結果はリポジトリのテストでは確認できません。
- トークン数は、子CLIのセッション記録（Codex: `$CODEX_HOME/sessions` の `token_count`、Claude: `$CLAUDE_CONFIG_DIR/projects` の `cost-state`）から集計し、`summary.json` の `token_usage` に記録します。読むのは数値だけで、本文は保存しません。
  - 対象は、同じworktreeで、runの開始から120秒以内に始まったセッションです。それがちょうど1つで、読めないファイルや大きすぎるファイル（64MB超）がない場合だけ記録します。決められなければ `null` です。
  - Codexは実行中に合計を書くため、結果の回収時に記録します。Claudeは終了時に `cost-state` を書くため、回収時は `null` になり、`finish-agent.sh` がpaneを閉じたあとに集計し直します。
  - 限界: 子と記録を結び付ける識別子はありません。同じworktreeで、同じproviderの別のセッションがその120秒の間に始まり、しかも自分の子の記録が無い場合は、他のセッションの値を記録してしまいます。同じworktreeでは同じproviderの子を同時に動かさないでください。
  - `input_tokens`／`output_tokens` はHerdrの値だけを入れ、`token_usage` の値では埋めません（2つのCLIで数え方が違うため）。Claudeの `cost_usd` はCLIが算出した値で、Codexでは記録されません。
- 子の最終応答の本文は、`session-result.py` が同じセッション記録から取り出し、runの状態ディレクトリの `result.md`（0600、32KiB以下）に保存します（Issue #71）。`summary.json` の `result_path`／`result_bytes` に場所と大きさを記録し、Rootはこれを1回だけ全文読みます。プロンプトと途中の記録は保存しません。`result.md` は `summary.json` と同じく自動では消しません。本文はそのまま保存されるため、taskで秘密を出力しないよう子に伝えます。
  - 使うのは、同じworktree・開始から120秒以内・最初のRootのプロンプトが `Task from Root:` とtaskの先頭行で始まる記録がちょうど1つで、完了（Codexの `task_complete`、Claudeの `end_turn`）が確かめられ、本文が空でないときだけです。どれかが崩れたら `null` にし、従来どおり画面の120行を出します。実行の成否は変えません。
  - 限界: 識別子がないことは上と同じです。本文を取り違えるとRootの受け入れの判断に響くため、迷う場合はすべて `null` にします。CLIの記録の形式が変わった場合も `null` になります。
- モデルの提供終了の通知（Anthropic・OpenAI の deprecations ページ）を見たら、`models.json` の該当値を差し替えます。差し替えるまで、該当 tier は起動前に失敗します。launch-gate の承認は provider＋model 単位のため、新しいモデルには新しい承認が必要です。

## タスク単位の起動ゲート（Issue #16）

`LAUNCH_TASK_ID` は明示必須です。run名、Pane、worktree、再開に依存しない同じIDを同じ承認済みタスクの全実行で使ってください。別タスクとは重複しないIDにします。`XDG_STATE_HOME` も全worktreeで共通のGit管理外ディレクトリに固定します。policyと予約は `${XDG_STATE_HOME:-$HOME/.local/state}/ai-agent-workflow-lite/launch-gate/<task-id>/state.json` に保存され、ユーザー専用のlockで排他的に更新されます。単位は **予約された起動枠1回**（Herdr の子CLI、または `eval-run.py` の評価の試行1回）です。状態ファイルの `unit` の値は互換のため `reserved child launch slots` のまま変えません。Pane作成の前に枠を予約するため、Pane作成失敗も枠を消費します。

`approve` は既に得たユーザーの明示承認を `--approval-ref` で**申告して記録する**コマンドです。ツールは会話上の承認を証明しません。初回作成、上限追加、provider/model/経路の追加にはそれぞれ新しい明示承認が必要です。承認履歴は追記され、既存の予約は減りません。`--approval-ref` はタスク内で一意な承認イベントIDとして扱います。同じ参照・同じ内容の再登録はno-opで、上限到達や明示停止も解除しません。同じ参照で内容を変更した再登録は拒否し、別途承認された追加枠には新しい参照を使います。各予約は承認レコードに紐付き、異なるprovider/model向けの枠を流用しません。許可済みの残枠内なら毎回の再承認は不要です。provider/modelは実際の `.agents/config/models.json` の選択値と一致させ、予約経路は共通の `run-agent` を指定します（`run-pair.sh` もこのrunnerを呼びます）。例えば追加承認後は `--additional-launches 2 --paths run-agent` で履歴を追記します。承認済みの組み合わせ以外、policy不在、状態不正、明示停止は起動を拒否します。

```bash
python3 .agents/scripts/launch-gate.py --task-id "$LAUNCH_TASK_ID" --worktree "$PWD" status
# ユーザーが停止を明示したとき:
python3 .agents/scripts/launch-gate.py --task-id "$LAUNCH_TASK_ID" --worktree "$PWD" stop
python3 tests/test-launch-gate.py
```

### 起動計画の一括承認（Issue #45）

複数の provider/model の承認を、ユーザーの `!` 実行2回（表示と記録）でまとめて記録できます。決定事項:

- **計画ファイルの置き場所:** Git作業ツリー外の任意の絶対パス（推奨 `${XDG_STATE_HOME:-$HOME/.local/state}/ai-agent-workflow-lite/launch-plans/<task-id>.json`）。所有者本人・通常ファイル・権限 `0600`・symlink不可・64KiB以下。実際に開いたファイルの実パスで作業ツリー外かを確かめます（Linuxの `/proc/self/fd` を使用）。
- **コマンド:** `launch-gate.py --task-id "$LAUNCH_TASK_ID" --worktree "$PWD" show-plan --plan <絶対パス>` で表示し、`... approve-plan --plan <絶対パス> --confirm <SHA-256先頭8文字>` で記録します。`--worktree` は既存コマンドと同じく現在のworktreeの絶対パスです。
- **確認の記録:** 状態ファイルと同じタスクディレクトリの `plan-confirmations.jsonl` に、1行1件のJSON（`plan_sha256`・`confirmed_at`・`source`・`approval_refs`）で追記します。

計画の形式は `{"task_id": "<task-id>", "launches": [{"provider": "...", "model": "...", "count": N, "path": "run-eval"}]}` です。`path` は行ごとに `run-agent` か `run-eval` を書け、省くと `run-agent` です（Issue #95）。`show-plan` は行ごとの経路を表示します。経路ごとに承認を数えるため、`run-eval` だけを書いた承認で `run-agent` は予約できません（`approve --paths run-agent run-eval` の承認は両方に使えます）。同じ内容を別の承認として追加するときは、任意の `label`（英数字・`_`・`-`）を変えます。provider/modelは英数字と `._:/+-` だけを受け付け、端末制御文字で表示を偽装できないようにします。`show-plan` は状態ディレクトリを作らず、何も書かずに、正規化した計画・SHA-256・組ごとの回数と合計を表示します。`approve-plan` は計画ファイルを1回だけ読み、そのバイト列のSHA-256の先頭8文字が `--confirm` と一致した場合だけ記録します。表示後に計画が差し替えられていれば、先頭8文字（32ビット）が偶然一致しない限り記録されません。一致した場合は、1つのlockの中で全組を検証して状態ファイルへ1回だけ書き込み、1組でも失敗すれば何も書きません。承認参照は `<SHA-256先頭16文字>-<組の番号>` なので、同じ計画を再記録しても二重に数えません。確認記録にあるSHA-256の計画は再利用できません（計画ファイル自体は移動・削除しません）。確認記録は状態ファイルより先に開き、開けなければ何も記録しません。状態の保存後・確認記録の追記完了前に異常終了した場合は、同じ計画を再実行します。枠は増えず、確認記録だけが補われます（途中で切れた末尾行は無視します）。1計画の合計は20回までです。状態ファイルの形式と承認レコードの項目は変わりません。

Rootは `approve-plan` を自分で実行しません（評価の試行の `run-eval` の承認も同じです）。Rootが計画を書きます。ユーザーはプロンプト欄で `! ... show-plan ...` を実行し、表示されたモデルと回数を読みます。納得した場合だけ `! ... approve-plan ... --confirm <8文字>` を実行します。`--confirm` は表示を見たことの申告であり、本人の確認を証明しません。これは公開前チェックと同じ**協調的な運用ゲート**です。同じユーザー・同じマシンでAIが同じコマンドや状態ファイルの直接編集で承認を記録することを強制的には防げません。承認の取り消しは今と同じくタスク全体の `stop` だけです。

各予約は `reserved` から `returned` / `failed` / `interrupted` / `prelaunch_error` に更新されます。強制終了などで `reserved` のままでも消費済みとして数え、自動返却や自動retryはしません。上限到達と明示停止は `stop.reason=limit_reached|explicit_stop` として残し、#15が参照できます。追加承認は上限到達だけを解除し、明示停止を解除しません。この停止状態は新規起動の拒否であり、稼働中の子を停止した証拠ではありません。子の所有者、実効停止能力、停止結果は別途確認してください。`LAUNCH_PATH` による経路の自己申告は受け付けません。使用量と単価は `unknown` のままであり、請求確定額や絶対的な課金上限を保証しません。

対象はこの `run-agent.sh` のCodex/Claude起動と、これを使う `run-pair.sh` です。後者では両worktreeで同じ `LAUNCH_TASK_ID` と `XDG_STATE_HOME` を渡し、policyに共通の `run-agent` 経路を許可してください。直接の `codex` / `claude` / `herdr agent start`、他のrunner、Root自身の推論、稼働中エージェントへの追加promptはこのゲートを通りません。policy/stateの手動編集や異なるstate homeの利用も防げないため、Rootが実際の割当とIDを照合します。モデルなしテストは予約動作の確認であり、実機AI起動や請求の検証ではありません。

### 評価の試行（Issue #95）

振る舞いの評価の試行は `.agents/scripts/eval-run.py` からだけ起動します。使い方、強制すること、被験に見せるもの、起動の規則での位置づけ、限界は orchestrate の Routing 6「Running trials」にあります。要点は次のとおりです。

- `init --design <Git外の絶対パス>` で設計を1回だけ固定し、`trial`、`score`、`status`、`list` で進めます。状態は `${XDG_STATE_HOME:-$HOME/.local/state}/ai-agent-workflow-lite/eval-run/<task-id>/` に置きます。
- `trial` は1回ごとに `launch-gate reserve --path run-eval` で枠を予約します。1回は480秒で打ち切るので、Claude Code の Bash の tool では `timeout` を `600000` にして実行します。
- 再現ケースでは、`baseline` が再現するまでほかの版を起動しません。被験は常に `claude -p --restricted --safe-mode`（`Read`/`Glob`/`Grep` のみ）で起動します。CLAUDE.md・Skill・hook は読み込まれません（Issue #95、Claude Code 2.1.330 で2回実測。版は検査しません）。
- 古い `launch-gate.py` は `run-eval` の承認を含む状態ファイルを読むと検査で止まります。同じ検査を使う Root 終了ゲート（`root-exit-check.py`）も止まります。古い branch の worktree で同じタスクを続けるときは、先に main を取り込んでください。

```bash
python3 tests/test-eval-run.py
```

## 開始・結果回収・受入・片付け

開始前に `run_id`・親Pane・agent名・cwd・summaryパスを出力し、Pane作成後は子IDも記録します。タスクは一度読み込んだ送信対象テキスト（Shellの末尾改行正規化後）のSHA-256で識別し、本文を保存しません。外部summaryの `phase` は最後に確認した段階（initialized / pane_created / agent_ready / prompt_wait / result_collected）、`status` はrunning / returned / failed / interrupted / prelaunch_errorです。prompt_waitは呼出し中であり、投入成功の証明ではありません。各checkpointは一時ファイルから置換しますが、強制終了後にプロセスがまだ生きているかは実Paneを再確認します。

結果回収後も `root_acceptance=pending`・`cleanup=retained` のままです。Rootが成果・focused testsを独立確認してから、返されたsummaryと短い検証メモで明示的に受け入れます。

```bash
bash .agents/scripts/finish-agent.sh /absolute/run.XXXXXXXX/summary.json 'Root検証: 成果とfocused testsを確認、秘密情報なし'
```

helperは同じ親Root・子Pane・agent名・cwd・idle/doneを照合し、受入記録→当該Paneのclose→親layout読戻しの順に処理します。これはRootの検証済みという申告を記録するもので、成果の正しさを自動判定しません。受入とclose結果は別管理で、close未確認ならacceptedでもretainedを残して停止します。close応答の消失も再送せずlayoutで確認し、closedはlayoutで裏付けられた場合だけ記録します。close後の記録失敗は、明示的な再実行で同じ受入Rootと元の検証メモを保持し、親が存在・子が不在ならcloseを再送せずclosedへ収束させます。受入済み・片付け済みの再実行はlayoutと一致する場合だけno-opです。

close要求前に `close_attempted=true` を保存します。要求後も子が見える場合、応答失敗や反映遅延の可能性があるため再実行でもcloseを再送せず、Rootの手動確認で停止します。信頼できる当該タスクのsummaryだけを使い、処理中にPaneを移動・再割当しないでください。失敗・非完了・本人不一致は保持して停止し、自動retry・worktree削除・mergeは行いません。旧summaryや失敗からの手動回復は、既存の本人・状態照合とRoot判断が必要です。決定論的な検証は `python3 tests/test-finish-agent.py`（Herdr模擬）で、実機検証と区別します。

## Root終了前の検査（Issue #15、実機受入前）

CodexとClaude Codeのユーザー設定に `.agents/scripts/root-exit-dispatch.py` をSessionStart/Stop hookとして1回登録すると、Herdr上のこのrepositoryのRootを自動で判定し、Rootが書いた必要作業一覧（`work.json`）と、そのpaneから起動した子runのsummaryを終了前に照合します。残作業があれば上限付きで継続させ、明示停止・予算停止・権限待ちでは停止します。導入手順、作業一覧の書式、守らない範囲は [Root終了ゲート](.agents/docs/root-exit-gate.md) を参照してください。fixtureテストはhook有効化や実機受入の証拠ではありません。

## Worker の branch / worktree 分離（Issue #4）

原則は **1 Writer = 1 branch = 1 worktree**。1つのIssueに2 Writerを並べる場合も、branchとworktreeはWriterごとに別にします。PRへの統合はRootが各差分を検証してから行います。Root が割当を直列に準備し、Worker ID・Issue・branch・絶対パスの対応をタスクに明記します。これは Git の編集分離であり、他のディレクトリへのアクセスを禁止する sandbox ではありません。

新規割当の例（リポジトリ内から実行）:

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

確認Shellは読取専用で、成功時に `Worker ID<TAB>Issue<TAB>branch<TAB>絶対パス` を返します。branchは `feature/issue<N>-<worker-id>`（新しい形）または `feature/issue<N>`（従来の形）。ディレクトリは `issue-<N>-<worker-id>` のほか、herdr の worktree（本体の checkout の `.herdr/worktrees/feature-issue<N>-<worker-id>`、branch は `feature/issue<N>-<worker-id>`）と `claude -w <任意の名前>` の worktree（本体の checkout の `.claude/worktrees/` の直下。作成後に `git -C <path> branch -m feature/issue<N>-<worker-id>` で branch 名を変える）を受け付けます。この2つの形では従来の形 `feature/issue<N>` を受け付けません。`codex --worktree` の worktree は detached HEAD なので割り当てられません（Issue #77）。herdr・claude の形は、Git の共通ディレクトリが本体の checkout の `.git` である場合だけ判定します（bare・`--separate-git-dir` の repository では拒否）。この2つの形の worktree は本体の checkout の中にあるので、Claude Code の子が本体側の `CLAUDE.md` や設定も読み込む可能性があります（未確認）。branchは引数のIssueとWorker IDから組み立てた2つの名前との完全一致で判定し、branch名からIssueやWorker IDを読み取りません（`feature/issue4-3-x` と `feature/issue43-x` の取り違えを防ぐため）。同じIssueで両方の形が並んでもよいですが、branchは別にします。従来の形 `feature/issue<N>` はbranch名にWorker IDを含まないため、確認Shellはそのbranchを使っていたのがどのWorkerかを確かめません。`feature/` 以外のbranchは受け付けません。IDは英数字・ハイフン・アンダースコア、Issueは先頭ゼロなしの正整数です。パスは実体の絶対パスへ解決されます。

確認Shellは対象リポジトリ内（既存のlinked worktree内も可）から実行します。呼出元と割当先の実体common Git directoryが一致しなければ拒否します。HEADは実在するcommitへ解決できる必要があり、unborn branchは拒否します。無視対象の生成物・キャッシュも割当前の汚れとして検出し、削除せず停止します。

Root は全割当の出力を比較し、**Issueは重複してよい。Worker ID・branch・worktreeの実体パスは重複してはいけない**ことを、既存の稼働中割当とも照合します。このShell単体は稼働中Workerの台帳ではなく、同じ割当を2プロセスへ渡すことまでは検出しません。Gitのbranchチェックも同一worktree内の複数Writerを防ぎません。確認と起動を別のRootから同時に行わないでください。

存在しないパス、worktreeルート以外、命名/branch不一致、detached HEAD、未追跡ファイルを含む汚れは拒否します。既存branchには `-b` が失敗し、別worktreeでcheckout済みのbranchはGitが拒否します。`-B` / `--force` / reset / 自動stashで回避しません。再開時は新規作成せず、Rootが既存割当と差分を確認してから判断します。作業開始後の汚れは正常なので、確認Shellは新規割当前のゲートとして使います。

Workerへのタスクには「指定した絶対worktreeパスだけで編集する。他Workerのパスで操作しない。branch切替、worktree削除、共有Git設定変更、mergeをしない」を含めます。起動先のcwdも確認してください。

## 独立した2成果物の並行実行（Issue #5）

RootはAGENTS.mdからorchestrate Skillを自動適用し、独立した複数成果物では最大2 Workerへの委譲を第一候補にします。先行成果への依存・同一ファイル/共有状態・CI/認証/外部サービスの競合を確認し、解消できなければ理由を一文で示して逐次実行します。軽微な修正のためだけにWorkerを増やしません。

Rootが上記手順で2割当を直列準備し、既存稼働割当との重複も照合した後:

```bash
LAUNCH_TASK_ID=issue-51-52 bash .agents/scripts/run-pair.sh claude worker-a 51 /absolute/issue-51-worker-a light /absolute/task-a.txt worker-b 52 /absolute/issue-52-worker-b light /absolute/task-b.txt
bash tests/test-pair.sh
```

51/52は使用例です。実際のIssue・branch・worktreeに置き換えます。引数はprofileの後にWorker ID・Issue・絶対worktree・tier・taskを2組。2組は同じIssueでもよいですが、Worker ID・branch・worktreeの実体パスのどれか1つでも同じなら `duplicate assignment` で拒否します。両方を起動前に検査し、既存run-agent.shを各cwdから並行実行します。出力はWorker/Issue接頭辞付きで、起動応答のPane ID・agent名・外部summaryとの対応を追跡できます。Rootは同じIDで状態と短い出力を読み、各差分とfocused testsを検証します。

一方が失敗しても他方を待ち、全体は非zeroで終了。自動再投入・peer停止・worktree削除・mergeはしません。成功PaneはRoot受入後にidentity/cwd/完了状態を再確認して閉じ、layoutで確認します。失敗Paneは診断用に残します。同時に別Rootから割当・起動しないでください。このShellは全稼働Writerの台帳ではありません。

test-pair.shは模擬runnerで時間的重なり・結果識別・失敗分離・重複拒否を確認するもので、実AI並行稼働の証拠ではありません。実機では別途2 Workerの同時working、片方のターン中断後の他方の継続、完了後の追加指示を確認しています。Esc後の背景プロセス全停止、実行中の追加指示、反復安定性は未検証です。

```bash
bash tests/test-worktree.sh
```

テストは一時Gitリポジトリで2つのworktreeを作成し、割当拒否・別ファイルの差分とbranch・worktree一覧・片方の失敗後に他方がcommitできることを確認します。テスト自身が作った一時領域だけを終了時に削除します。実運用の停止/失敗ではworktreeとbranchを残し、自動cleanupやmergeはしません。

実環境での確認項目: 起動直前のcwd/branch/割当対応、両Workerの差分と `git worktree list --porcelain`、片方を中断した後の他方の継続、他方のファイルが混入しないこと。Issue #5で別Pane・別worktreeの同時稼働、ターン中断の分離、個別成果検証を確認済みです。背景プロセス全停止の保証とは区別します。設計判断と測定結果はWikiへ、親Issue #2へは結果と残課題を共有します。

## 重要なルール

1. 難易度とリスクを分離する。**`.agents/` の編集というだけで deep にしない**。auth・権限・sandbox境界・破壊的変更などは個別に判断する。
2. 権限内での通常の修正、lint/test、指摘の修正は継続する。許可されていない破壊的変更・権限昇格・仕様変更・PR merge は勝手に実行しない。
3. Herdr の存在を環境変数だけでは判定しない。実際の pane と layout を検証し、確認できなければ**明示的に停止**する。無断の代替ランタイム起動はしない。
4. 最大2 Writer、1 worktreeに1 Writer。ReaderとReviewerは合計最大1体を初期上限とし、子エージェント全体は最大3体（Rootを除く）。これはRootの割当規約であり、runnerの自動上限制御ではない。ReaderはWriter枠には数えないが、無制限には増やさない。自動リトライ・再帰委譲は非対応。失敗時に原因が確認できるよう Pane は残す。
5. 出力を大量に再読しない。サブエージェントは最後に短い作業結果を返す。
6. 役割と権限を分ける。**Writer**は承認済み範囲を専用worktreeで編集する。**Reader**はコード読解・依存/仕様調査・原因候補の整理を行い、**Reviewer**は変更の妥当性・リスクを独立評価する。Reader/Reviewerは初回・追加指示とも編集・commit/push・外部状態変更・子起動は禁止で、指摘を得てもWriterへ自動昇格しない。修正とファイル生成が必要なテストはRoot/Writerが担当する。Claude Writerは `--permission-mode dontAsk` と `--allowedTools`（Read/Glob/Grep/Edit/Write、`bash tests/*`・`python3 tests/*`、`git status`/`git diff`/`git log` は固定形のみ）で起動する。許可外の操作は許可待ちにならずに拒否される。これは許可待ちを避けるための設定で、隔離境界ではない（Writerが書いた `tests/` 内のスクリプトは実行できる）。CLAUDE.md/AGENTS.mdを読ませるため `--safe-mode` は付けない。ユーザー/プロジェクト設定（対象repoの `.claude/settings*.json` を含む）の許可ルールとhooksは追加で適用されるため、Rootは起動前に確認する。未信頼フォルダでは起動時の信頼確認で停止するため、Rootは信頼済みの場所で起動する。Codexはread-only指定で起動する。Claude Reader/Reviewerは `--permission-mode dontAsk --safe-mode --restricted --strict-mcp-config --tools Read Glob Grep` で起動する。エージェントに見えるツールはRead/Glob/Grepだけで、書込み・shell・network・MCP・子起動のツールは無い。`--restricted` によりユーザー/プロジェクト/ローカル設定ファイルの許可ルールは無視され、Read/Glob/Grepは作業ディレクトリ内に限定される（symlink経由の外部参照も拒否）。`--safe-mode` によりプロジェクトのhooks・CLAUDE.md/AGENTS.md・skills・pluginsは読み込まれないため、禁止事項はRootのタスク本文で伝える。managed settingsは適用される。Claude Codeのプロセス自体は `~/.claude` へのセッション記録とモデルAPI通信を行う。作業ディレクトリ内の未追跡・ignore対象ファイル（`.env` 等）は読めるため、報告に秘匿情報を含めないようタスクで指示する。Herdrのpaneは対話入力で、先頭の `!` はshell、`/` はslash commandとしてツール制限外で実行される。runnerは初回入力の先頭行を `Task from Root:` に固定する。Rootは追加入力を `!` や `/` で始めない。Readerは `git show`/`git log` 等のコマンドを実行できないため、必要な履歴はRootがタスクに含める。この拒否挙動はClaude Code 2.1.314でIssue #24の際に実機確認した（初期化イベントのツール一覧、敵対的な設定ファイル・hooks、作業ディレクトリ外/symlink、Herdr pane上の `!` 入力）。runnerはCLIのバージョンを検査しない（Issue #30）。以降の版でフラグの意味が変わるリスクはユーザーが受容した。挙動に疑いがあれば同じ確認をやり直す。拒否を権限変更で回避しない。
7. Readerは独立した調査がRootの負担を減らす場合だけ起動する。軽微な検索・決定論的チェックはRootが直接行う。専用Herdr Paneを与えるが、変更しないため別worktreeは必須ではない。固定commitの根拠はSHAとpath:line、変更中のツリーの根拠はlive表記・観測時刻・内容hashで分け、未コミット行をSHAの内容として報告しない。確認済み事実・仮説・未確認を分け、Rootが採用前に根拠を再照合する。起動直前・再開時には既存Pane/agentと全タスク割当を照合し、残存Reader/Reviewerも枠に数える。所有者・役割・全割当を確認できなければ新規起動を止める。並行する複数Rootによる無調整起動は非対応。具体的手順は [orchestrate Skill](.agents/skills/orchestrate/SKILL.md) を参照する。

## 記録の配置

- **[設計原則（GitHub Wiki）](https://github.com/takaturn/ai-agent-workflow-lite/wiki/Design%E2%80%90Principles):** 設計判断、実験結果、失敗から得た知見。初期ページの作成後はここを記録の入口とする。Wikiへの自動書き込み機能はv0にはありません。
- **GitHub Issues:** 修正すべきバグや次の改善タスク。
- **${XDG_STATE_HOME:-~/.local/state}/ai-agent-workflow-lite/**: 実行メタデータ（ユーザー専用権限）。プロンプト本文や大量ログを自動保存しない。
- **${XDG_CACHE_HOME:-~/.cache}/ai-agent-workflow-lite/**: 今後必要になった場合のみ、一時データ。

実行記録はGit管理外です。GitHub Wikiは本体とは別のGitリポジトリで、公開設定に注意してください。実行状態や機密情報をWikiへ貼らないでください。

## 成功基準

3つの現実的なタスクで、単独エージェントと比較し **完了時間・利用者の介入・トークン消費（取得可能な場合）・正確さ・Paneによる進捗確認の容易さ** を確認します。トークン値を取得できなければ `unavailable` とし、節約できたと主張しません。

新しい仕組みを増やす前に、ユーザーにとっての改善を測定します。


## Gitの送信前hook

Git公式の [pre-push仕様](https://git-scm.com/docs/githooks#_pre_push) に従い、通常の `git push` から自動実行するhookを導入します。Gitが渡す送信ref/OIDを使うため、Rootが範囲を手入力する必要はありません。Git公式はhook仕様を定め、秘密検出には別途Gitleaksを使用しています。

```bash
python3 .agents/scripts/install-gitleaks-hook.py
python3 tests/test-gitleaks-hook.py
```

installerは `git rev-parse --git-path hooks/pre-push` へ自己完結した実行可能なコピーを配置し、読み戻して検証します。`core.hooksPath` が既に設定済み、異なるhookが存在、symlinkやsymlinkの親ディレクトリなどの場合は上書きしません。同じコピーなら再実行はno-opです。hookの更新は `python3 .agents/scripts/install-gitleaks-hook.py --upgrade`（既定は `origin`、別のremoteは `--upgrade --remote <name>`）で行います。新しいソースがremoteの既定branch（remote自身がHEADとして示すbranch）の版と完全一致し、既存hookがその既定branchの履歴にある版（Issue #36 以前の `scripts/pre-push-gitleaks.py` を含む）と完全一致するときだけ置き換えます。手元の `refs/remotes/<remote>/HEAD` が指すbranchとOIDは `ls-remote --symref` でremoteのHEADと照合し、手元のsymrefの付け替えや `workflow.baseBranch` による上書きは受け付けません。`--upgrade` で置き換わるのはmerge済みのhookだけです。通常の導入（`--upgrade` なし）は、既存hookがない場合に手元のソースをそのまま入れます。置換直前に既存hookを再照合し、`os.replace` で途切れず置換します。同一ユーザーの非協調的な同時変更を防ぐOSの隔離ではありません。未知のhook・symlink・`core.hooksPath` 設定・既定branchにない版は拒否します。更新後も実体一致を読み戻します。コピーはbranch切替に依存せず、共通Git directoryを使うlinked worktree全体に適用されます。cloneごとに導入が必要です。新規cloneの送信元準備では上記installerを実行し、成功と実行可能なhookの一致を確認してからpushを許可します。リポジトリへの配置やCI成功だけでhookは有効になりません。未導入cloneや受信側の制御は未検証であり、全送信者を保護したとは扱いません。

新規refは到達可能な全commit履歴、既存refはGitが通知する旧OIDから新OIDへの追加履歴を検査します。旧OIDをローカルで解決できなければ新OIDの履歴全体を検査します。複数ref、force push、途中で削除した内容、commit message、生のcommitヘッダー/mergetag、merge固有差分、annotated tag messageも対象です。表示用の色付けやreplace/graftを無効化して元のobjectを検査します。shallow cloneは履歴未確認として拒否します。commitへ解決できないtag、binary patch/non-UTF8など未対応入力は拒否します。submoduleを含むindex/送信履歴は、親hookで子の送信先を保護できないため未対応として拒否します（設定・CLI両方の再帰pushを含む）。refの削除は新しい内容を送らないため検査対象外です。

Gitleaksは組み込みルールを明示して使用し、repo/env設定やignoreコメントでの抑制を受け付けません。scanner不在・検出・異常・timeoutはpush失敗とし、候補値・生の診断出力・認証情報を含む可能性のあるremote URLは表示しません。テストは使い捨てのローカルbare repositoryで実際のpushを行い、拒否時に受信refが変わらないことを確認します。実Gitleaksによる検証とは区別します。

これはローカルhookです。`--no-verify` や設定変更による無効化はGitの機能として可能であり、サーバー側の強制ではありません。CIだけでは公開前の防止になりません。PR/Issue本文・コメントはGitを通らないため、次節の公開前ゲートとRootの文脈確認が引き続き必要です。自動検出0件で機密情報全般の不在は保証しません。

## 外部公開前チェック

`publication-check.py` は外部書込み前の協調的な運用ゲートです。Gitleaksが必要です。Rootは自動検査に先立ち、個人情報・顧客/社内情報・内部URL/パス・LLM会話やログの引用などを文脈確認します。`--context-reviewed` はその申告であり、内容の安全性を自動証明しません。

例えば、投稿本文をファイルに固定し、対象と実行コマンドを明示します（既に投稿承認がある場合だけ実行）。`prepare` が出力した記録パスを同じ対象の `publish` へ渡します。

```bash
python3 .agents/scripts/publication-check.py prepare --policy-root "$PWD" --target owner/repo:pr:19 \
  --file /tmp/pr-body.md --context-reviewed -- \
  gh pr edit https://github.com/owner/repo/pull/19 --body-file /tmp/pr-body.md
python3 .agents/scripts/publication-check.py publish --policy-root "$PWD" --target owner/repo:pr:19 \
  --file /tmp/pr-body.md --receipt /absolute/path/printed-by-prepare.json -- \
  gh pr edit https://github.com/owner/repo/pull/19 --body-file /tmp/pr-body.md
```

pushは同様に `--git-range origin/main..HEAD` と送信する正確なrefspecを指定します。全送信commit・途中で削除した内容・commit message・merge固有差分を検査します。整形ログに現れない追加ヘッダー/mergetagもraw commit objectとして検査し、OIDと内容ハッシュを検査記録へ含めます。rangeは両端をcommitへ解決した `base..head` 形式だけを受け付けます。binary patch、NULを含むファイル、UTF-8でない入力は対応外として公開を停止します。画像・アーカイブなどは専用の内容確認手順が必要です。複数ref、tag、添付物などは全対象を明示して確認できる場合に限ります。`--file` は複数指定できます。target文字列はRootが実送信先と一致を確認します。secretをcommand引数に含めず、認証は既存の安全な設定を使ってください。

未検査・scanner失敗/不在・候補検出・本文/commit範囲/command/cwd/target変更・既使用記録は拒否します。直前に自動再検査し、送信要求の前に記録を使用済みにします。失敗した送信を再試行する場合も新しい検査記録が必要です。記録は `${XDG_STATE_HOME:-$HOME/.local/state}/ai-agent-workflow-lite/publication-check/` に対象ファイルのパスとハッシュ、commit範囲のハッシュ、commandのハッシュ、時刻、文脈確認申告だけを保存します。秘密の候補値・本文・scanner生出力は保存しません。

raw CLIによる迂回、対象の列挙漏れ、確認後に別プロセスが入力を変更する競合、外部サービス側で生成されるログは自動保護しません。対象を固定し、単一Rootで操作し、送信後に実対象を読み戻します。自動検出0件を「秘匿情報なし」の保証にしません。モデルなしの動作検証は `python3 tests/test-publication-check.py` です。

#### Issue・PR の本文とコメントの textlint（Issue #106）

`prepare` は、公開するコマンドの引数から本文のファイルを読み取り、gitleaks の検査のあとに textlint を実行します。本文の判定は `.agents/scripts/pubtext.py` にまとめ、`prepare`・`publish` と Claude Code の PreToolUse hook（`.agents/scripts/publish-route-hook.py`）が同じものを使います。

- 対象: `gh issue|pr create|new|edit|comment` と `pr review` の `--body-file`／`-F`、`close`・`reopen` の `--comment`、`gh api` の `-F <名前>=@<file>`（名前が `body` で終わるか `[body]` を含むもの）。本文のファイルは `--file` に含めます。
- 止めるもの（exit 3）: 引数に直接書いた本文（`-b`、`-f body=`）、標準入力、`--editor`・`--web`・`--template`・`--fill` の類・`--recover`、`gh api --input`、ファイルから読む GraphQL と `resolveReviewThread` 以外の mutation、先頭が `gh` でないコマンド（`env gh`、`bash -c 'gh …'`）。
- 指摘（`ai-tech-writing-guideline` と英語だけの行を除く）があれば、「行:ルール名」の一覧と8桁の値を出して止めます。直して `prepare` をやり直すか、残す指摘を判断したうえで `--lint-reviewed <値>` を付けます。指摘が0件になることは求めません。
- npx の取得の失敗や時間切れ（100秒）は `npx-failed`、結果が読めないときは `textlint-error` です。同じ本文でその失敗を10分以内に見たあとだけ、`--lint-skip <区分>` で公開できます。
- `--lint-base <旧本文>` を付けると、旧本文と同じ行（チェックボックスの状態は無視）の指摘を扱わず、その件数を記録します。
- 検査記録には区分・件数・値・本文のハッシュを残し、`publish` でも本文と照合します。本文と textlint の出力は表示も保存もしません。npx には `GH_TOKEN` などを渡さず、`PATH`・`HOME`・ロケール・`TMPDIR`・`npm_config_*`・プロキシと証明書の変数だけを渡します。

限界:

- 協調的な仕組みで、意図的な迂回は防ぎません。
- Codex では hook が効きません。Codex のサンドボックスでネットワークが閉じていれば、毎回 `npx-failed` になります。
- `--lint-reviewed` の値は、止まったときの出力を写せば付けられます。指摘を読んで判断したかまでは確かめません。
- hook はシェルのすべての書き方を読み解けません。読み解けない形のうち `xargs`・`eval` などと hook 自体の異常は確認画面にします。
- GitHub の MCP ツールなど、Bash 以外から書き込む経路は対象外です。
- `gh pr merge` の本文（merge commit の message）、`gh release`・`gh gist`・`gh discussion` は対象外です。
- npx には小文字の `npm_config_*` だけを渡します。大文字の `NPM_CONFIG_*` でレジストリや証明書を設定している環境や、`.npmrc` がトークンの環境変数を参照する構成では、`npx-failed` になります。
- `prepare` は最長で、gitleaks（入力ごとに35秒）と textlint（100秒）を足した時間がかかります。Bash ツールの待ち時間は300秒にします。


### 公開対策の受入範囲と残るリスク

ユーザーと合意した今回の到達点は、repo管理・AGENTS.mdの禁止ルール・hookによる誤操作防止です。同じ主体による意図的な無効化、未導入clone、raw API投稿などを技術的に排除する保証はありません。この残存リスクを受容した範囲で受入を判断し、Root全面隔離や迂回不能を達成したとは扱いません。post-push CIを公開前防止の代わりにしません。

`.agents/config/publication-policy.json` は保護対象を列挙します。保護対象を変更したcommitも、ローカルの承認なしにcommit・push・PR作成できます。人の確認はPRのmergeに一本化しています（Issue #85）。一覧は次の3か所で使います。

- CIの `protected-changes` jobが、pull_requestで保護対象に当たる変更ファイルの一覧をjob summaryへ表示します（`.agents/scripts/protected-changes.py`）。一覧はbase commitとPR側の `publication-policy.json` の和集合で、script はbase commitの版を実行するので、PRが一覧やscriptを書き換えても通知は消えません。ただしpull_requestではworkflow定義自体はPR側のものが使われ、`.github/workflows` は保護対象に含まれないため、PRがworkflowを書き換えた場合の表示は信頼できません。該当があってもCIは失敗しません。
- 公開前チェックが、prepareからpublishの間に保護対象が変わったら送信を止めます。
- `review-depth-router` のSECURITY_GATEです。

mainのrulesetはPR必須・必要承認数0です。AIが `gh pr merge` を実行しないことはAGENTS.mdの協調的な運用ルールで、技術的には強制されません。repoはpublicなので、ルールを弱めたcommitもfeature branchへのpush時点で公開されます。mainに入るのを止めるのは人のmergeだけです。秘密情報は従来どおりGitleaksが止めます。AIが作業中に保護対象を書き換えてその場で従うことや、導入済みの `.git/hooks/pre-push` を直接書き換えることは、以前のguardでも防げていませんでした。

Claude Codeのproject hook（`matcher: "Agent"` の委譲手段hook）は、workspaceを信頼したうえで `/hooks` で定義が読み込まれていることを確認して初めて有効と扱います。設定ファイルの配置だけでは有効と報告しません。`disableAllHooks` などのユーザー設定で無効化できる点はAGENTS.mdの受容済みリスクです。エラー/timeoutがCLI側でfail-openになる可能性もあり、native pre-pushの拒否確認と各CLI実機の拒否確認は分けます。グローバル設定は変更しません。[Codex hook仕様](https://learn.chatgpt.com/docs/hooks)


## 隔離publisherの実装

`.agents/scripts/publisher.py`、`publisher-sandbox.py`、`install-publisher.py` と隔離fixtureは検討過程のプロトタイプとして残しています。[実装した契約・未検証範囲](.agents/docs/publisher-boundary.md)を参照してください。現在のRoot/host toolの権限は変わっていません。今回の受入や通常の公開手順にpublisherの配備・Root切替は要求せず、拡張もしません。

### 既存cloneの移行（Issue #85）

Issue #85 より前に導入したcloneには、承認状態とguardのコピー、guardを呼ぶ旧pre-push hookが残っています。次の順で移行します。

1. Issue #85 のPRをpushするときは、旧pre-pushが送信commitを1つずつ承認済みsnapshotと照合します。PRを1 commitにsquashしてから、人が承認します。承認後にレビューの修正をpushする場合は、旧hookが残っている間はsquashと承認をやり直します。PRのHEADでは `policy-guard.py` が削除済みなので、導入済みのguardを使います: `python3 "$(git rev-parse --git-common-dir)/hooks/workflow-policy-guard.py" approve --approval-ref <参照>`
2. 手順3はmerge直後、ほかのworktreeのrebaseより先に行えます。merge後、全worktreeをmerge後のcommitへrebase（または作り直し）してから、全sessionを再起動します。Codexはhook定義の再trustが要ります。旧 `.claude/settings.json` を持つworktreeが残ったまま手順4に進むと、そのworktreeのtool呼び出しがすべて拒否されます。
3. merge後のcommitにあるworktreeで（旧worktreeのinstallerは旧仕様のため使わない）、`git fetch origin` と `git remote set-head origin --auto` のあと `python3 .agents/scripts/install-gitleaks-hook.py --upgrade` でpre-push hookを更新し、`.git/hooks/pre-push` が新しいソースと完全一致することを確かめます（`cmp "$(git rev-parse --git-common-dir)/hooks/pre-push" .agents/scripts/pre-push-gitleaks.py`）。
4. 最後に共通Git directoryの `workflow-policy-approvals.json`、`hooks/workflow-policy-guard.py`、`.workflow-policy.lock` を削除します。
5. 移行が済んだら、別のPRで `publication-policy.json` から `.agents/scripts/policy-guard.py` のentryを外します。

公開receiptはpolicy root・common directory・現在の保護対象snapshotを固定します。snapshotが変わったら文脈確認とprepareからやり直します。Wiki公開のpolicy rootは作業を管理する本体を指定します。
