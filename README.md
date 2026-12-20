# ai-council

> A mediator that runs multi-AI collaboration: several models propose, debate, build, and review each other's work. AI-assisted development.

複数のAIモデルに同じ依頼を独立に検討させ、匿名化した提案を相互評価し、
議長役が反例と検査結果を優先して方針を決めるための、小さな仲介スクリプトです。
多数決はしません。必要に応じて作者役が成果物を作り、別の参加者がレビューし、
一度だけ修正する流れも回せます。

> このプロジェクトはAIの支援を受けて開発されました（AI-assisted development）。
> 動作や安全性は利用者自身の環境で確認してください。

## 仕組み

- `mediator.py` — 進行役。提案 → 匿名評価 → 議長決定（→ 制作 → レビュー → 修正）を
  段階ごとに進め、承認されていない段階では止まります。
- `driver.py` — 参加者1人分の実行役。OpenCode のローカルサーバーを起動して
  プロンプトを送り、最終回答を取り出します。
- `materials/opencode-*.jsonc` — 参加者ごとの接続設定の例（後述）。
- `example*.json` — 実行設定の例。安全のため、そのままでは実行されません（後述）。
- `test_*.py` — モデルを呼ばない単体テスト。

参加者は2〜4人で、名前は `gemini` / `zai` / `nim` / `typhoon` の4つに固定されています。
各参加者は別々のプロバイダーとして扱われ、回答は匿名化されて他の参加者に渡ります。

## 前提条件（重要）

このリポジトリ単体では動きません。次を自分で用意する必要があります。

1. **Python 3**（標準ライブラリのみ使用）
2. **OpenCode CLI** — `opencode` がPATHにあるか、環境変数 `OPENCODE_BIN` で
   実行ファイルのパスを指定してください。
3. **参加者ごとのローカルプロキシ** — 各参加者は
   `http://127.0.0.1:<ポート>/...` のOpenAI互換（またはプロバイダー互換）
   エンドポイントへ接続します。ポートは `mediator.py` の `PORTS` に固定されています。

   | 参加者名 | ポート | 設定ファイル |
   |---|---|---|
   | `gemini` | 18765 | `materials/opencode-gemini.jsonc` |
   | `zai` | 18769 | `materials/opencode-zai.jsonc` |
   | `nim` | 18771 | `materials/opencode-nim.jsonc` |
   | `typhoon` | 18772 | `materials/opencode-typhoon.jsonc` |

   つまり、実APIキーを保持して上流APIへ中継する小さなプロキシを、
   参加者ごとにローカルで立てる前提の設計です。プロキシ自体はこのリポジトリに
   含まれていません。ポートや参加者名を変えたい場合は `mediator.py` の
   `PORTS` と設定ファイルを合わせて書き換えてください。

### APIキーの扱い

- 実APIキーは**プロキシ側**（環境変数やプロキシの設定）で保持してください。
  このリポジトリの設定ファイルや実行設定JSONに実キーを書かないでください。
- `driver.py` は参加者プロセスへダミーのキー値（`dummy-local-key`）だけを渡します。
  プロキシはこのダミー値を受け付け、実キーへの差し替えをプロキシ側で行う想定です。
- 設定ファイルの `env` には環境変数名（例: `OPENCODE_GEMINI_PROXY_KEY`）だけが
  書かれており、値そのものは含まれていません。

### モデル名について

`materials/` の例に入っているモデル名は作成時点のものです。
自分のプロキシ／契約で使えるモデル名に合わせて書き換えてください。
参加者名（`gemini` など）は単なる内部ラベルで、実際にどのモデルを
割り当てるかは設定ファイル次第です。

## 使い方

実行設定JSONを用意して渡します。

```sh
python3 mediator.py example.json
```

ただし同梱の `example*.json` は安全のため `"public": false` かつ
`"approved": []` になっており、そのまま実行しても承認待ちで止まります。
実際に回す場合は内容を確認したうえで、少なくとも次を設定してください。

- `"public": true` — 依頼内容を外部モデルへ送ってよいことの確認。
  個人情報や非公開情報を含む依頼には使わないでください。
- `"approved": [...]` — 実行を許可する段階のリスト。
  段階名は `proposal` / `evaluate` / `chair` / `produce` / `review` /
  `revise` / `search` / `check` です。許可していない段階に到達すると止まります。
- `"task"` — 依頼文。
- `"mode"` — `"discuss"`（議論して方針を決める）または
  `"review"`（制作とレビューだけを行う）。
- 任意: `"participants"`、`"author"`、`"chair"`、`"reviewers"`、
  `"produce": true`（議論後に制作もする）、`"output": "files"` と
  `"files": ["index.html"]`（成果物をファイルとして受け取る）、
  `"call_limit"`、`"seconds"`（全体の制限時間）、`"call_seconds"`、
  `"check": ["コマンド", "引数", ...]`（成果物へのローカル検査コマンド。
  終了コードだけが参加者に共有されます）。

実行するとカレントディレクトリに `council-XXXXXX/` が作られ、
各段階のプロンプト・回答・`brief.json`・`summary.json` が保存されます。
この記録には依頼文とモデルの回答がそのまま入るため、公開リポジトリへ
コミットしないでください（`.gitignore` で除外済みです）。

検索（`"tools": "search"`、既定）を使う場合は、SearXNG互換の
`GET /search?q=...&format=json` を返すローカル検索サービスと
`"search_port"` の指定が必要です。不要なら `"tools": "text"` にしてください。

## テスト

モデルやプロキシなしで実行できます。

```sh
python3 -m unittest discover -v
```

## 注意

- 参加者プロセスにはツール権限を与えていません（全拒否で上書きします）。
  成果物はテキスト／JSONとして受け取り、仲介側が保存します。
- モデルの回答は信頼できない入力として扱ってください。検査コマンドや
  ファイル保存は仲介側の検証を通りますが、生成物の内容そのものの
  安全性は保証しません。
- APIの利用料金・レート制限・各プロバイダーの利用規約は利用者の責任です。

## 商標について

Gemini、NVIDIA、Z.ai、Typhoon、OpenCode などの名称は、各権利者の商標または
登録商標です。本プロジェクトはこれらの事業者とは提携・公認関係にありません。
名称は接続先・利用ツールの説明のためにのみ使用しています。

## ライセンス

MIT License（[LICENSE](LICENSE) を参照）。
