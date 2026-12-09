<p align="center"><img src="frontend/public/arpdex-logo.png" alt="ARPDex logo" width="144"></p>

<p align="center"><a href="README.md">English</a> | <a href="docs/README.zh-CN.md">简体中文</a> | <a href="docs/README.zh-TW.md">繁體中文</a> | <a href="docs/README.ja.md">日本語</a></p>

# ARPDex

ARPDex collects AI papers into a local SQLite library for browsing, searching and reading. It deduplicates papers across sources, scores them against your research topics, and can generate structured notes and trend reports. PDF archiving, Obsidian export and Google Drive sync are optional.

- Daily discovery brings in arXiv and other configured academic sources. Venue sync includes OpenReview (ICLR, NeurIPS, ICML), ACL Anthology (ACL, EMNLP, NAACL, EACL), PMLR (ICML, AISTATS, COLT) and CVF OpenAccess (CVPR, ICCV, WACV). Coverage varies by proceedings year.
- The first screening pass ranks candidates. ARPDex summarizes the highest scoring eligible papers, up to `screening.daily_max_summaries` per run.
- A UTC daily model budget defaults to USD 2. `budget.max_calls_per_run` can add a call limit. A tripped limit stops further paid calls and preserves completed work. The budget uses recorded cost estimates, so configure token prices for custom paid providers. Requests with unknown prices are logged without a cost estimate.
- The API log view and `GET /api/dashboard/api-logs` show model and academic source calls with provider, status, timing and usage. Showcase disables this endpoint and background tasks.
- The UI language selector supports English, 简体中文, 繁體中文 and 日本語. Set `default_language` in YAML or `APP_LANGUAGE` in the environment to choose the default language for generated notes and reports (`en`, `zh-CN`, `zh-TW`, `ja`).

## Quick start

Install [uv](https://docs.astral.sh/uv/), Node.js 24 or later and pnpm 11 or later. The backend uses Python 3.13, which uv can install. From the repository root, start the backend in one terminal.

```sh
cd backend
uv sync --locked
uv run uvicorn arpdex.api.main:create_app --factory --host 127.0.0.1 --port 8000
```

In a second terminal from the repository root, start the frontend and open [localhost:5173](http://localhost:5173).

```sh
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

The public repository ships a portable `config/topics.yaml`. Keep credentials in the environment or an untracked root `.env`. The UI and the following venue preview can start before you configure a model.

```sh
cd backend
uv run arpdex sync-venues --sources openreview,acl_anthology,pmlr,cvf --year 2025 --limit 20 --dry-run
uv run pytest -v
```

## Configure models and storage

In the YAML file selected above, set the `screen`, `deep_summary` and `trend_report` routes to model IDs served by your chosen providers. The example `research_model` endpoint and IDs are placeholders.

| Provider | Configuration |
| --- | --- |
| OpenAI Compatible | Define a provider with `protocol: openai_compatible`, its API root (often ending in `/v1`) and `api_key_env`. Set the named variable in `.env` or your environment. The same protocol supports compatible hosted and self-hosted gateways. |
| Gemini | Select `gemini` and set `GEMINI_API_KEY`. Gemini supports inline PDF inputs in the deep summary route. |
| Anthropic | Select `anthropic` and set `ANTHROPIC_API_KEY` for the Messages API. |
| Ollama | Start Ollama locally, download the desired model and route to `ollama` using that model ID. The default OpenAI-compatible endpoint is `http://127.0.0.1:11434/v1`. |

`pricing.input_per_million` and `pricing.output_per_million` are USD per million tokens. Check the provider's rates before enabling automated runs. The open-source template stores data under `./data/`. Set `OBSIDIAN_ENABLED=true` and `OBSIDIAN_DIR` for note export, or follow the [Drive setup guide](docs/CLOUD_SETUP.md) for cloud runs. The public GitHub Actions schedule is opt-in with `ENABLE_DAILY_WORKFLOW=true`. Start with a manual dry run before setting secrets and enabling the schedule.

## Showcase and licensing

Use `APP_EDITION=showcase` with a reviewed SQLite snapshot for a public read-only site. The [showcase architecture](docs/SHOWCASE_ARCHITECTURE.md) describes snapshot preparation, deployment boundaries and links to upstream PDFs.

Source code and documentation templates use [Apache-2.0](LICENSE). Papers and upstream records follow their applicable original terms. Generated notes, tags and reports may carry a separate content notice. See the [data and content licensing statement](DATA_LICENSE.md).

## Check the public source tree

From the public repository root, use Python 3.13 to check a clean checkout before installing dependencies. CI can run the same command.

```sh
python -B backend/scripts/check_privacy.py .
```

The check exits with a nonzero status if it finds credential patterns, absolute drive paths, database or environment files, or unreviewed binaries.
