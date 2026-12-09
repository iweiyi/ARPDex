# 云端每日运行与本地同步

启用定时任务后，GitHub Actions 每天在 UTC 01:17 运行。云端将 PDF、精读 Markdown 和同步清单上传到部署者的 Google Drive。电脑上线后，`sync-cloud` 从 Drive 桌面端的挂载目录导入新清单，并在启用 Obsidian 集成时导出精读笔记。

## 创建 Google OAuth 桌面客户端

1. 打开 [Google Cloud Console](https://console.cloud.google.com/)，创建或选择一个项目。在 **API 和服务 → 库** 启用 **Google Drive API**。
2. 在 **Google Auth Platform** 配置应用名称、联系邮箱和受众。个人 Gmail 账号使用 **External**。测试期间加入自己的 Google 账号作为测试用户。长期定时运行时，在正式授权前将发布状态设为 **In production**。处于 **Testing** 的 External 应用获得的 Drive refresh token 通常在 7 天后过期。[Google 令牌有效期说明](https://developers.google.com/identity/protocols/oauth2#expiration)
3. 在 **Data Access** 声明最小权限作用域 `https://www.googleapis.com/auth/drive.file`。ARPDex 使用应用自身创建的目录和文件。Google 也允许用户通过 Picker 逐项授予访问权限，此部署流程使用脚本创建目录。[Google Drive 作用域说明](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)
4. 在 **Clients** 创建 **Desktop app** 类型的 OAuth 客户端。下载客户端 JSON，并将它保存在仓库外。

## 一次性获取离线令牌和目录 ID

从项目根目录开始运行授权脚本。将示例 JSON 路径替换为下载文件的实际路径。

```sh
cd backend
uv sync --locked --no-dev
uv run --no-sync python scripts/setup_gdrive_oauth.py --client-secrets "../client_secret.json"
```

在浏览器中登录 Drive 桌面端同步所用的同一 Google 账号，并完成授权。脚本使用 `127.0.0.1` 临时回调和 PKCE。省略 `--root-folder-id` 时，脚本在 Google Drive 根目录查找应用可访问的 `AI-Paper-Intel`，缺失时创建。若已有由同一应用创建的目录，附加 `--root-folder-id "<文件夹 ID>"` 可指定目录。文件夹 ID 位于 Drive 网页地址的 `/folders/` 之后。

使用 `ARPDex` 作为目录名时，附加 `--root-folder-name ARPDex`，并将本机的 `GDRIVE_DIR` 指向对应的挂载目录。脚本只查找、创建或校验指定名称的目录。

授权成功后，脚本在终端打印 `GOOGLE_DRIVE_REFRESH_TOKEN` 和 `GOOGLE_DRIVE_ROOT_FOLDER_ID`。将这两项直接复制到 GitHub Secrets。把终端输出和客户端 JSON 当作凭据保管。[Google 桌面应用授权流程](https://developers.google.com/identity/protocols/oauth2/native-app)

### 从全盘权限迁移到 `drive.file`

1. 暂停云端每日工作流并导入旧目录中尚未同步的清单。若旧目录由 Drive 网页或桌面端创建，先在 Drive 中重命名该目录以保留原归档，也便于识别脚本新建的同名根目录。
2. 在 Google Cloud 的 **Data Access** 移除 `https://www.googleapis.com/auth/drive`，添加 `drive.file`。在 Google 账号的第三方连接页面撤销旧应用授权，使旧令牌失效。[Google 账号连接管理](https://support.google.com/accounts/answer/13533235)
3. 重新运行授权脚本。若旧根目录在新权限下不可访问，省略 `--root-folder-id` 并清除当前终端的 `GOOGLE_DRIVE_ROOT_FOLDER_ID` 值，由脚本创建根目录。
4. 替换 GitHub Secrets 中的刷新令牌和目录 ID。若使用了新根目录，将本机 `GDRIVE_DIR` 指向对应挂载路径。旧目录保留已归档 PDF，本地数据库已有的旧 PDF 路径在目录重命名后需要重新定位。手动运行一次正式任务，确认新目录出现清单后恢复定时工作流。

## 配置 GitHub Actions

1. 将项目提交到 GitHub 仓库的默认分支，并启用 Actions。定时工作流从默认分支运行。`17 1 * * *` 是 UTC 01:17，对应北京时间 09:17。GitHub 高负载时实际启动时间可能延后。[GitHub 定时触发规则](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
2. 打开仓库 **Settings → Secrets and variables → Actions → New repository secret**。添加下表中的六项。

| Secret | 值的来源 |
| --- | --- |
| `DEEPSEEK_API_KEY` | DeepSeek API Key |
| `GEMINI_API_KEY` | Gemini API Key |
| `GOOGLE_DRIVE_CLIENT_ID` | 桌面客户端 JSON 的 `installed.client_id` |
| `GOOGLE_DRIVE_CLIENT_SECRET` | 桌面客户端 JSON 的 `installed.client_secret` |
| `GOOGLE_DRIVE_REFRESH_TOKEN` | 授权脚本的输出 |
| `GOOGLE_DRIVE_ROOT_FOLDER_ID` | 授权脚本的输出 |

3. 在 **Actions → Daily papers → Run workflow** 先选择 `days=1`、`dry_run=true`，检查论文来源的输出。干跑只检查来源与候选。随后取消 `dry_run`，手动执行一次正式运行，核对日志中的 `SyncState/daily_manifest_…json` 以及实际生成的归档文件。
4. 在公开仓库确认手动运行成功后，添加仓库变量 `ENABLE_DAILY_WORKFLOW=true` 来放行后续定时任务。公开模板在缺少必需 Secrets 时跳过正式抓取。

云端扫描以最近已结束的 UTC 日历日为窗口终点。`SyncState/cloud_state.json` 保存上次完成日期和最近 45 天已完成精读或低于精读线的论文标识。后续任务跳过这些论文，并回看上次扫描日期以补采延迟收录的数据。自动扩展最多覆盖 7 个日历日。来源抓取失败或模型处理提前中断时保留补采起点。补抓更早日期时手动设置 `days`。选择 `exact_window=true` 或使用 CLI 的 `--exact-window` 可关闭自动扩展。

云端 runner 使用临时 SQLite。启用每日预算时，任务先加载当日已发布清单的模型用量，再按同一 UTC 日期累计估算成本。可通过仓库的 Actions 变量 `DAILY_BUDGET_USD` 覆盖 YAML 中的默认每日 2 美元。预算熔断时，任务保留已生成的 PDF、笔记和清单，并报告 `partial`。清单以运行日期和 UUID 命名。Drive 返回 HTTP 413 时使用可续传上传会话。[Drive 上传方式](https://developers.google.com/workspace/drive/api/guides/manage-uploads)

## 电脑上线后导入

1. 确认 Google Drive 桌面端已使用同一账号登录，并在挂载目录中找到 `AI-Paper-Intel/SyncState`。在根目录 `.env` 将 `GDRIVE_DIR` 指向 `AI-Paper-Intel` 目录。开源配置默认关闭 Drive 和 Obsidian 集成，可按需设置 `DRIVE_ENABLED=true` 和 `OBSIDIAN_ENABLED=true`。`SQLITE_PATH` 保持在本地磁盘，笔记目标使用 `OBSIDIAN_DIR`。
2. 可先检查当前清单与 PDF 的就绪情况，再导入。

```sh
cd backend
uv run arpdex sync-cloud --dry-run
uv run arpdex sync-cloud
```

也可在前端任务中心点击 **同步云端增量**。程序先确认清单引用的 PDF 已出现在挂载目录，再写入本地 SQLite、刷新 Obsidian 笔记并登记清单。清单早于 PDF 到达时会暂缓，下次同步重试。干跑只检查清单和挂载文件。正式同步保留本地阅读状态和更新的精读内容。随清单导入的 LLM 与学术 API 日志标记为 `cloud`，同一个运行 UUID 只记账一次。

## 配置 Windows 计划任务

1. 在 PowerShell 运行 `(Get-Command uv).Source`，复制 `uv.exe` 的完整路径。
2. 打开 **任务计划程序 → 创建任务**。在 **常规** 中使用 Drive 桌面端所在的 Windows 用户，选择 **仅当用户登录时运行**，以访问该用户会话中的挂载目录。
3. 添加 **登录时** 触发器。设置延迟 2 分钟，之后可每 15 分钟重复，覆盖挂载或文件稍晚就绪的情况。
4. 在 **操作** 中选择 **启动程序**。填写以下值。

| 字段 | 值 |
| --- | --- |
| 程序或脚本 | 步骤 1 得到的 `uv.exe` 完整路径 |
| 添加参数 | `run arpdex sync-cloud` |
| 起始于 | 本机项目的 `backend` 目录完整路径 |

5. 在 **设置** 中将重复启动规则设为 **不启动新实例**。保存后，在任务计划程序中右键 **运行**。查看最近运行结果，并在本地论文库核对新增条目。挂载目录不可访问或清单暂缓时，等待 Drive 同步后再运行。
