<p align="center"><img src="../frontend/public/arpdex-logo.png" alt="ARPDex 徽标" width="144"></p>

<p align="center"><a href="../README.md">English</a> | <a href="README.zh-CN.md">简体中文</a> | <a href="README.zh-TW.md">繁體中文</a> | <a href="README.ja.md">日本語</a></p>

# ARPDex

ARPDex 将 AI 论文汇集到本地 SQLite 论文库，供浏览、搜索和阅读。应用可跨来源去重、按研究主题评分、生成结构化精读笔记与趋势报告。可按需启用 PDF 归档、Obsidian 导出和 Google Drive 同步。

- 每日流程从 arXiv 等已配置的学术来源抓取论文。顶会同步支持 OpenReview（ICLR、NeurIPS、ICML）、ACL Anthology（ACL、EMNLP、NAACL、EACL）、PMLR（ICML、AISTATS、COLT）和 CVF OpenAccess（CVPR、ICCV、WACV）。具体覆盖以各年份论文集为准。
- 初筛后按评分从高到低精读，单次任务上限由 `screening.daily_max_summaries` 控制。
- 模型每日预算默认 2 美元，按 UTC 日与已记录的估算成本计算。`budget.max_calls_per_run` 可限制单次任务调用数。达到上限后停止后续付费调用，已完成的工作会保留。自定义付费模型应提供单价，无单价的请求只记调用与用量。
- API 日志页面和 `GET /api/dashboard/api-logs` 提供模型与学术源的调用状态、耗时和用量。公开展示模式关闭该接口和后台任务。
- 界面支持 English、简体中文、繁體中文、日本語。使用 `default_language` 或环境变量 `APP_LANGUAGE` 设置笔记和报告的默认语言，取值为 `en`、`zh-CN`、`zh-TW`、`ja`。

## 快速启动

安装 [uv](https://docs.astral.sh/uv/)、Node.js 24 或更新版本及 pnpm 11 或更新版本。后端使用 Python 3.13，可由 uv 安装。在一个终端从仓库根目录启动后端。

```sh
cd backend
uv sync --locked
uv run uvicorn arpdex.api.main:create_app --factory --host 127.0.0.1 --port 8000
```

在另一个终端从仓库根目录启动前端，然后打开 [localhost:5173](http://localhost:5173)。

```sh
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

公开仓库自带可移植的 `config/topics.yaml`。凭据保存在环境变量或未跟踪的根目录 `.env` 中。浏览界面和以下顶会预览无须模型凭据。

```sh
cd backend
uv run arpdex sync-venues --sources openreview,acl_anthology,pmlr,cvf --year 2025 --limit 20 --dry-run
uv run pytest -v
```

## 模型与存储

在所选 YAML 的 `model_routes` 中为 `screen`、`deep_summary`、`trend_report` 指定实际模型 ID。模板的 `research_model` 为配置示例。

| 提供方 | 配置 |
| --- | --- |
| OpenAI Compatible | 使用 `protocol: openai_compatible`、服务 API 根地址（通常以 `/v1` 结尾）和 `api_key_env`，在环境变量或 `.env` 中设置凭据。托管服务和自建兼容网关均可接入。 |
| Gemini | 选择 `gemini` 并设置 `GEMINI_API_KEY`。Gemini 精读支持内联 PDF。 |
| Anthropic | 选择 `anthropic` 并设置 `ANTHROPIC_API_KEY`，使用 Messages API。 |
| Ollama | 启动本机 Ollama，下载所需模型并指定模型 ID，选择 `ollama`。默认地址为 `http://127.0.0.1:11434/v1`。 |

`pricing.input_per_million` 和 `pricing.output_per_million` 的单位均为每百万 token 的美元费率。开源配置将数据写入 `./data/`。通过 `OBSIDIAN_ENABLED=true` 和 `OBSIDIAN_DIR` 启用笔记导出，或参照 [Drive 配置指南](CLOUD_SETUP.md) 启用云端同步。公开工作流的定时运行由仓库变量 `ENABLE_DAILY_WORKFLOW=true` 开启，先手动干跑，再配置 Secrets 和开启定时任务。

## 展示站与许可

使用 `APP_EDITION=showcase` 和经过审核的 SQLite 快照提供公开只读站点。快照、部署隔离与 PDF 外链规则见 [展示站架构](SHOWCASE_ARCHITECTURE.md)。

源代码和文档模板采用 [Apache-2.0](../LICENSE)。论文和上游记录遵循其原始条款。精读笔记、标签及趋势报告可采用独立内容许可。详情见 [数据与内容许可](../DATA_LICENSE.md)。
