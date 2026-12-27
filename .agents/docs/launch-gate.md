# タスク単位の起動ゲート（Issue #16、#138）

`run-agent.sh` が子 CLI を起動する前に、タスクごとの起動回数を `launch-gate.py` で予約する仕組みの仕様です。

## タスク ID と state の場所

`LAUNCH_TASK_ID` は明示必須です。同じ承認済みタスクの全実行で、同じ ID を使ってください。ID は run 名、Pane、worktree、再開に依存させません。別タスクとは重複しない ID にします。`XDG_STATE_HOME` も、全 worktree で共通の Git 管理外ディレクトリに固定します。

予約は次のファイルに保存され、ユーザー専用の lock で排他的に更新されます。

```text
${XDG_STATE_HOME:-$HOME/.local/state}/ai-agent-workflow-lite/launch-gate/<task-id>/state.json
```

単位は **予約された起動枠1回**（Herdr の子 CLI）です。状態ファイルの `unit` の値は、互換のため `reserved child launch slots` のまま変えません。Pane 作成の前に枠を予約するため、Pane 作成の失敗も枠を消費します。

## 自動の許可と上限

起動の前に承認を記録する手順はありません（Issue #138）。`reserve` は、使える承認が残っていなければ、1回分の自動の許可を記録して予約します。自動の許可の参照は `auto-<番号>` です。

自動の許可は、タスクごとに `LAUNCH_LIMIT`（既定6）回までです。上限に達したら予約を断ります。ほかに使える承認がなければ、`stop.reason=limit_reached` を残します。`LAUNCH_LIMIT=0` にすると、自動の許可を使いません。従来どおり、記録した承認の範囲だけで起動します。

`LAUNCH_LIMIT` を変えるのはユーザーだけです。Root は上限を上げません。上限を超える起動は、ユーザーの承認を得て `approve` で記録します。上限の値は保存されず、呼び出しごとに環境変数から読みます。

承認だけの規則で記録された `limit_reached` は、自動の許可が残っていれば `reserve` が解除します。明示停止（`stop`）は、最初の起動の前に実行しても記録され、自動の許可より優先します。

## 上限を超える起動の承認（`approve`）

上限を超えて起動するときは、ユーザーの明示承認を得てから `approve` で記録します。`approve` は、既に得た承認を `--approval-ref` で**申告して記録する**コマンドです。会話上の承認を証明しません。

`auto-` で始まる参照は使えません。同じ参照・同じ内容の再登録は no-op です。同じ参照で内容を変えた再登録は拒否します。各予約は承認レコードに紐付きます。異なる provider/model 向けの枠を流用しません。

予約経路は共通の `run-agent` です（`run-pair.sh` もこの runner を呼びます）。評価の試行用の `run-eval` は、起動するものがなくなったので（Issue #134）、新しい承認・予約では受け付けません。この経路を含む古い状態ファイルは読めますが、その承認は使えません。状態不正と明示停止は起動を拒否します。

```bash
python3 .agents/scripts/launch-gate.py --task-id "$LAUNCH_TASK_ID" --worktree "$PWD" status
# ユーザーが停止を明示したとき:
python3 .agents/scripts/launch-gate.py --task-id "$LAUNCH_TASK_ID" --worktree "$PWD" stop
# 上限を超える起動をユーザーが承認したとき:
python3 .agents/scripts/launch-gate.py --task-id "$LAUNCH_TASK_ID" --worktree "$PWD" approve \
  --approval-ref '<承認記録の参照>' --provider claude --model claude-haiku-5-5 \
  --additional-launches 1 --paths run-agent
python3 tests/test-launch-gate.py
```

## 予約の状態と停止

各予約は `reserved` から `returned` / `failed` / `interrupted` / `prelaunch_error` に更新されます。強制終了などで `reserved` のままでも、消費済みとして数えます。自動返却や自動 retry はしません。

上限到達と明示停止は `stop.reason=limit_reached|explicit_stop` として残し、Root 終了ゲート（Issue #15）が参照できます。`approve` での追加は上限到達だけを解除し、明示停止を解除しません。

この停止状態は新規起動の拒否であり、稼働中の子を停止した証拠ではありません。子の所有者、実効停止能力、停止結果は別途確認してください。`LAUNCH_PATH` による経路の自己申告は受け付けません。使用量と単価は `unknown` のままです。請求確定額や絶対的な課金上限を保証しません。

## 対象と限界

対象は `run-agent.sh` の Codex/Claude 起動と、これを使う `run-pair.sh` です。後者では、両 worktree で同じ `LAUNCH_TASK_ID` と `XDG_STATE_HOME` を渡してください。

次のものはこのゲートを通りません。

- 直接の `codex` / `claude` / `herdr agent start`
- 他の runner
- Root 自身の推論
- 稼働中エージェントへの追加 prompt

state の手動編集や、異なる state home の利用も防げません。そのため、Root が実際の割当と ID を照合します。モデルなしテストは予約動作の確認であり、実機 AI 起動や請求の検証ではありません。
