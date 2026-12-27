# 子の起動・回収・受入（runner の仕様）

`run-agent.sh` が子 CLI を選んで起動し、結果を回収し、Root の受入のあとに片付けるまでの仕様です。手順の判断は orchestrate Skill にあり、この文書は runner と helper の振る舞いと Root が守ることを書きます。

## モデルの選び方（Issue #43）

`run-agent.sh` は role・provider・tier の組で、`models.json` の `roles.<provider>.<role>.<tier>` を選びます。tier はモデル名を含まない用途の名前で、呼び出し側はモデル ID を知りません。

次のものは、起動予約と Pane 作成より前に失敗します。別の entry やモデルへ黙って切り替えません。

- 未定義の role・tier
- model/effort の欠落・空値
- `efforts.<provider>` にない effort

Codex の `ultra`（自動でタスクを委譲する）は、再帰委譲をしない規則と合わないため、一覧に入れていません。

普段使い（Root）のモデルは、リポジトリでは設定せず、各自のユーザー設定で切り替えます。保護対象の `.claude/settings.json` や `.codex` は変更しません。適用結果はリポジトリのテストでは確認できません。

### モデルの提供終了

モデルの提供終了の通知（Anthropic・OpenAI の deprecations ページ）を見たら、`models.json` の該当値を差し替えます。差し替えるまで、該当 tier は起動前に失敗します。`approve` で記録した承認は provider＋model 単位のため、新しいモデルでは使えません（自動の許可は上限まで使えます。[起動ゲート](launch-gate.md)）。

## 起動の設定

### Claude Writer

Claude Writer は `--permission-mode dontAsk` と `--allowedTools` で起動します。許可するツールは次のとおりです。

- Read/Glob/Grep/Edit/Write
- `bash tests/*`・`python3 tests/*`
- `git status`/`git diff`/`git log`（固定形のみ）

許可外の操作は、許可待ちにならず拒否されます。これは許可待ちを避けるための設定で、隔離境界ではありません（Writer が書いた `tests/` 内のスクリプトは実行できます）。CLAUDE.md/AGENTS.md を読ませるため、`--safe-mode` は付けません。

ユーザー/プロジェクト設定（対象 repo の `.claude/settings*.json` を含む）の許可ルールと hooks は、追加で適用されます。そのため、Root は起動前に確認します。未信頼フォルダでは起動時の信頼確認で停止するため、Root は信頼済みの場所で起動します。

### Reader・Reviewer

Codex は read-only 指定で起動します。Claude Reader/Reviewer は次のフラグで起動します。

```text
--permission-mode dontAsk --safe-mode --restricted --strict-mcp-config --tools Read Glob Grep
```

エージェントに見えるツールは Read/Glob/Grep だけです。書込み・shell・network・MCP・子起動のツールはありません。`--restricted` により、ユーザー/プロジェクト/ローカル設定ファイルの許可ルールは無視されます。Read/Glob/Grep は作業ディレクトリ内に限定されます（symlink 経由の外部参照も拒否）。

`--safe-mode` により、プロジェクトの hooks・CLAUDE.md/AGENTS.md・skills・plugins は読み込まれません。そのため、禁止事項は Root のタスク本文で伝えます。managed settings は適用されます。

Claude Code のプロセス自体は、`~/.claude` へのセッション記録とモデル API との通信をします。作業ディレクトリ内の未追跡・ignore 対象ファイル（`.env` 等）は読めます。そのため、報告に秘匿情報を含めないようタスクで指示します。

### 対話入力の注意

Herdr の pane は対話入力です。先頭の `!` は shell、`/` は slash command として、ツール制限の外で実行されます。runner は初回入力の先頭行を `Task from Root:` に固定します。Root は追加入力を `!` や `/` で始めません。Reader は `git show`/`git log` 等のコマンドを実行できないため、必要な履歴は Root がタスクに含めます。

### CLI の版

runner は CLI のバージョンを検査しません（Issue #30）。以降の版では、フラグの意味の変化もありえます。挙動に疑いがあれば、次の拒否の確認をやり直します。拒否を権限変更で回避しません。

- 初期化イベントのツール一覧
- 敵対的な設定ファイル・hooks
- 作業ディレクトリ外/symlink
- Herdr pane 上の `!` 入力

## 開始・結果回収・受入・片付け

開始前に、`run_id`・親 Pane・agent 名・cwd・summary パスを出力します。Pane 作成後は子 ID も記録します。タスクは、一度読み込んだ送信対象テキストの SHA-256 で識別し、本文を保存しません。このテキストは、Shell が末尾の改行を正規化したあとのものです。外部 summary の `phase` と `status` は次の値をとります。

| 項目 | 値 |
|---|---|
| `phase`（最後に確認した段階） | initialized / pane_created / agent_ready / prompt_wait / result_collected |
| `status` | running / returned / failed / interrupted / prelaunch_error |

prompt_wait は呼出し中であり、投入成功の証明ではありません。各 checkpoint は一時ファイルから置換します。強制終了後にプロセスがまだ生きているかは、実 Pane を再確認します。

結果回収後も `root_acceptance=pending`・`cleanup=retained` のままです。Root が成果・focused tests を独立確認してから、返された summary と短い検証メモで明示的に受け入れます。

```bash
bash .agents/scripts/finish-agent.sh /absolute/run.XXXXXXXX/summary.json 'Root検証: 成果とfocused testsを確認、秘密情報なし'
```

helper は、同じ親 Root・子 Pane・agent 名・cwd・idle/done を照合します。そして、受入記録→当該 Pane の close→親 layout 読戻しの順に処理します。これは Root の検証済みという申告を記録するもので、成果の正しさを自動判定しません。

受入と close 結果は別管理です。close 未確認なら、accepted でも retained を残して停止します。close 応答の消失も再送せず、layout で確認します。closed は、layout で裏付けられた場合だけ記録します。

close 後の記録失敗は、明示的な再実行で同じ受入 Root と元の検証メモを保持します。親の存在と子の不在を確かめたら、close を再送せず closed へ収束させます。受入済み・片付け済みの再実行は、layout と一致する場合だけ no-op です。

close 要求前に `close_attempted=true` を保存します。要求後も子が見える場合は、応答失敗や反映遅延の可能性があります。そのため再実行でも close を再送せず、Root の手動確認で停止します。

信頼できる当該タスクの summary だけを使い、処理中に Pane を移動・再割当しないでください。失敗・非完了・本人不一致は保持して停止し、自動 retry・worktree 削除・merge は行いません。旧 summary や失敗からの手動回復は、既存の本人・状態照合と Root 判断が必要です。決定論的な検証は `python3 tests/test-finish-agent.py`（Herdr 模擬）で、実機検証と区別します。

## トークン数と子の最終応答

### トークン数

トークン数は子 CLI のセッション記録から集計し、`summary.json` の `token_usage` に記録します。Codex では `$CODEX_HOME/sessions` の `token_count` を読みます。Claude では `$CLAUDE_CONFIG_DIR/projects` の `cost-state` を読みます。読むのは数値だけで、本文は保存しません。

対象は、同じ worktree で、run の開始から120秒以内に始まったセッションです。それがちょうど1つで、読めないファイルや大きすぎるファイル（64MB 超）がない場合だけ記録します。決められなければ `null` です。

Codex は実行中に合計を書くため、結果の回収時に記録します。Claude は終了時に `cost-state` を書くため、回収時は `null` になります。そのあと `finish-agent.sh` が pane を閉じてから集計し直します。

子と記録を結び付ける識別子はありません。そのため、次の2つが重なると、他のセッションの値を記録してしまいます。

- 同じ worktree・provider の別セッションが120秒内に始まる
- 自分の子の記録が無い

同じ worktree では、同じ provider の子を同時に動かさないでください。子の役割は問いません。Reader・Reviewer が Writer と同じ worktree を読む場合（orchestrate）も、同じ provider なら当たります。

`input_tokens`／`output_tokens` は Herdr の値だけを入れ、`token_usage` の値では埋めません（2つの CLI で数え方が違うため）。Claude の `cost_usd` は CLI が算出した値で、Codex では記録されません。トークン値を取得できなければ `unavailable` とし、節約できたと主張しません。

### 子の最終応答（Issue #71）

子の最終応答の本文は、`session-result.py` が同じセッション記録から取り出します。保存先は、run の状態ディレクトリの `result.md`（0600、32KiB 以下）です。`summary.json` の `result_path`／`result_bytes` に場所と大きさを記録し、Root はこれを1回だけ全文読みます。プロンプトと途中の記録は保存しません。`result.md` は `summary.json` と同じく自動では消しません。本文はそのまま保存されるため、task で秘密を出力しないよう子に伝えます。

本文を使うのは、記録が次をすべて満たすときだけです。

- 同じ worktree で、開始から120秒以内に始まった
- 初回の入力が `Task from Root:` と task の先頭行で始まる
- 上の2つに当たる記録がちょうど1つ
- 完了が確かめられる
- 本文が空でない

初回の入力は、Root が子に送る最初のプロンプトです。完了は、Codex では `task_complete`、Claude では `end_turn` で確かめます。どれかが崩れたら `null` にし、従来どおり画面の120行を出します。実行の成否は変えません。

識別子がない限界は、上のトークン数と同じです。本文を取り違えると Root の受け入れの判断に響くため、迷う場合はすべて `null` にします。CLI の記録の形式が変わった場合も `null` になります。
