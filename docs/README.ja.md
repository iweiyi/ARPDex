<p align="center"><img src="../frontend/public/arpdex-logo.png" alt="ARPDex のロゴ" width="144"></p>

<p align="center"><a href="../README.md">English</a> | <a href="README.zh-CN.md">简体中文</a> | <a href="README.zh-TW.md">繁體中文</a> | <a href="README.ja.md">日本語</a></p>

# ARPDex

ARPDex は AI 分野の論文をローカルの SQLite ライブラリに収集し、閲覧・検索できるようにします。複数の取得元で重複する論文を統合し、研究テーマに沿ってスコアを付け、構造化された精読ノートや動向レポートを生成します。PDF の保存、Obsidian へのエクスポート、Google Drive との同期は必要に応じて有効にできます。

- 日次処理は arXiv など、設定した学術情報源から論文を取得します。会議論文の同期は OpenReview（ICLR、NeurIPS、ICML）、ACL Anthology（ACL、EMNLP、NAACL、EACL）、PMLR（ICML、AISTATS、COLT）、CVF OpenAccess（CVPR、ICCV、WACV）に対応します。収録範囲は開催年によって異なります。
- 一次選別後、条件を満たす論文をスコア順に精読します。1 回の実行で精読する件数は `screening.daily_max_summaries` で設定できます。
- モデルの既定予算は UTC の日付ごとに 2 米ドルです。記録済みの推定費用が上限に達すると、以降の有料呼び出しを停止し、完了済みの結果を保持します。`budget.max_calls_per_run` で 1 回の実行あたりの呼び出し回数も制限できます。独自の有料モデルには料金を設定してください。料金が不明な場合も呼び出しと使用量は記録されます。
- API ログ画面と `GET /api/dashboard/api-logs` で、モデルおよび学術情報源へのリクエストの結果、所要時間、使用量を確認できます。公開展示モードではこのエンドポイントとバックグラウンドタスクを無効にします。
- 画面は English、简体中文、繁體中文、日本語に対応します。ノートとレポートの既定言語は YAML の `default_language` または環境変数 `APP_LANGUAGE` で選べます。指定値は `en`、`zh-CN`、`zh-TW`、`ja` です。

## クイックスタート

[uv](https://docs.astral.sh/uv/)、Node.js 24 以降、pnpm 11 以降をインストールします。バックエンド用の Python 3.13 は uv でインストールできます。リポジトリのルートから、最初のターミナルでバックエンドを起動します。

```sh
cd backend
uv sync --locked
uv run uvicorn arpdex.api.main:create_app --factory --host 127.0.0.1 --port 8000
```

別のターミナルでリポジトリのルートからフロントエンドを起動し、[localhost:5173](http://localhost:5173) を開きます。

```sh
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

公開リポジトリにはポータブルな `config/topics.yaml` が含まれます。認証情報は環境変数か、Git の管理対象外のルート `.env` に保存してください。画面の閲覧と以下の同期プレビューはモデルの設定前でも実行できます。

```sh
cd backend
uv run arpdex sync-venues --sources openreview,acl_anthology,pmlr,cvf --year 2025 --limit 20 --dry-run
uv run pytest -v
```

## モデルとストレージの設定

選択した YAML で `screen`、`deep_summary`、`trend_report` に実際のモデル ID を設定します。テンプレートの `research_model` は設定例です。

| プロバイダー | 設定 |
| --- | --- |
| OpenAI Compatible | `protocol: openai_compatible`、API のベース URL（通常は `/v1` で終わります）、`api_key_env` を設定し、対応する環境変数に認証情報を指定します。互換性のあるホスティングサービスや自前のゲートウェイも利用できます。 |
| Gemini | `gemini` を選択し、`GEMINI_API_KEY` を設定します。精読時に PDF を直接入力できます。 |
| Anthropic | `anthropic` を選択し、`ANTHROPIC_API_KEY` を設定すると Messages API を使用できます。 |
| Ollama | ローカルの Ollama を起動し、モデルを取得します。`ollama` とモデル ID を指定します。既定の URL は `http://127.0.0.1:11434/v1` です。 |

`pricing.input_per_million` と `pricing.output_per_million` は 100 万トークンあたりの米ドル料金です。公開版の設定は `./data/` にデータを保存します。ノート出力には `OBSIDIAN_ENABLED=true` と `OBSIDIAN_DIR` を設定し、クラウド同期には [Drive 設定ガイド](CLOUD_SETUP.md) を参照してください。公開ワークフローの定期実行はリポジトリ変数 `ENABLE_DAILY_WORKFLOW=true` で有効になります。まず手動でドライランし、その後に Secrets と定期実行を設定してください。

## 公開展示とライセンス

`APP_EDITION=showcase` と公開範囲を確認済みの SQLite スナップショットを使用すると、読み取り専用の公開サイトを構成できます。スナップショットの作成方法、実行環境の分離、PDF の外部リンクは [展示サイトの設計](SHOWCASE_ARCHITECTURE.md) を参照してください。

ソースコードとドキュメントのテンプレートは [Apache-2.0](../LICENSE) です。論文と取得元のレコードには元の利用条件が適用されます。精読ノート、タグ、動向レポートには別途コンテンツの利用条件を定めることができます。[データとコンテンツの利用条件](../DATA_LICENSE.md) を参照してください。
