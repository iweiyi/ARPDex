<p align="center"><img src="../frontend/public/arpdex-logo.png" alt="ARPDex 標誌" width="144"></p>

<p align="center"><a href="../README.md">English</a> | <a href="README.zh-CN.md">简体中文</a> | <a href="README.zh-TW.md">繁體中文</a> | <a href="README.ja.md">日本語</a></p>

# ARPDex

ARPDex 將 AI 論文收錄到本機 SQLite 論文庫，供使用者瀏覽、搜尋與閱讀。系統會跨來源合併重複記錄、依研究主題評分，並可產生結構化精讀筆記與趨勢報告。PDF 封存、Obsidian 匯出與 Google Drive 同步均可依需求啟用。

- 每日流程從 arXiv 與其他已設定的學術來源取得論文。會議同步支援 OpenReview（ICLR、NeurIPS、ICML）、ACL Anthology（ACL、EMNLP、NAACL、EACL）、PMLR（ICML、AISTATS、COLT）和 CVF OpenAccess（CVPR、ICCV、WACV）。實際收錄範圍依各年度論文集為準。
- 初篩後，依分數由高至低精讀符合條件的論文，每次執行上限由 `screening.daily_max_summaries` 控制。
- 每日模型預算預設為 2 美元，依 UTC 日期累計已記錄的估算費用。`budget.max_calls_per_run` 可另設每次執行的呼叫上限。觸及限制後停止後續付費呼叫，已完成的成果會保留。自訂付費模型應提供費率，系統會記錄費率未知的請求及用量。
- API 紀錄頁面與 `GET /api/dashboard/api-logs` 可查看模型和學術來源的請求狀態、耗時及用量。公開展示模式會關閉此端點與背景工作。
- 介面支援 English、简体中文、繁體中文、日本語。可透過 YAML 的 `default_language` 或環境變數 `APP_LANGUAGE` 設定筆記與報告的預設語言。代碼為 `en`、`zh-CN`、`zh-TW`、`ja`。

## 快速啟動

安裝 [uv](https://docs.astral.sh/uv/)、Node.js 24 以上及 pnpm 11 以上。後端使用 Python 3.13，可由 uv 安裝。從儲存庫根目錄在一個終端機啟動後端。

```sh
cd backend
uv sync --locked
uv run uvicorn arpdex.api.main:create_app --factory --host 127.0.0.1 --port 8000
```

在另一個終端機從儲存庫根目錄啟動前端，接著開啟 [localhost:5173](http://localhost:5173)。

```sh
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

公開儲存庫隨附可攜式 `config/topics.yaml`。將憑證放在環境變數或未納入版本控制的根目錄 `.env`。瀏覽介面和下列會議同步預覽可在設定模型前使用。

```sh
cd backend
uv run arpdex sync-venues --sources openreview,acl_anthology,pmlr,cvf --year 2025 --limit 20 --dry-run
uv run pytest -v
```

## 模型與儲存

在選用的 YAML 中為 `screen`、`deep_summary` 與 `trend_report` 設定有效的模型 ID。範本的 `research_model` 為示例。

| 供應商 | 設定 |
| --- | --- |
| OpenAI Compatible | 設定 `protocol: openai_compatible`、API 根網址（通常以 `/v1` 結尾）與 `api_key_env`，再設定對應的憑證環境變數。支援相容的託管服務與自建閘道。 |
| Gemini | 選擇 `gemini`，設定 `GEMINI_API_KEY`。精讀可使用內嵌 PDF。 |
| Anthropic | 選擇 `anthropic`，設定 `ANTHROPIC_API_KEY` 以使用 Messages API。 |
| Ollama | 啟動本機 Ollama，下載模型並指定其 ID，選擇 `ollama`。預設網址為 `http://127.0.0.1:11434/v1`。 |

`pricing.input_per_million` 與 `pricing.output_per_million` 以每百萬 token 的美元費率為單位。開源設定將資料存放在 `./data/`。設定 `OBSIDIAN_ENABLED=true` 與 `OBSIDIAN_DIR` 可匯出筆記，雲端同步請見 [Drive 設定指南](CLOUD_SETUP.md)。公開排程由儲存庫變數 `ENABLE_DAILY_WORKFLOW=true` 啟用，請先手動預演，再設定 Secrets 與排程。

## 展示站與授權

以 `APP_EDITION=showcase` 搭配審核過的 SQLite 快照，可提供公開唯讀站點。請參考 [展示站架構](SHOWCASE_ARCHITECTURE.md) 取得快照製作、部署隔離及 PDF 外部連結規則。

原始碼與文件範本採用 [Apache-2.0](../LICENSE)。論文與上游記錄遵循各自的原始條款。精讀筆記、標籤及趨勢報告可採獨立內容授權。詳見 [資料與內容授權聲明](../DATA_LICENSE.md)。
