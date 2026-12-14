# 造物引擎：火山方舟商品生图智能体

这是一个可在 Windows 本机单用户使用的商品图工具。它通过火山方舟 Agent 规划和 Seedream 生图，保存对话与图片版本，并提供美图 DesignKit 商品套图、轻量图层编辑器和学习中心。

## 已实现的完整工作流

1. 新建或恢复对话，上传 PNG、JPEG 或 WebP 商品图（最大 30MB）。
2. 用自然语言描述白底图、场景图、比例或修改要求；直接要求会固化为逐项验收清单，智能体给出的修改建议只有在用户确认具体编号或“全部采用”后才执行。
3. 首次生成把上传商品图作为不可变原始参考；继续修改固定按“原始商品图、上一版结果”顺序送入模型，自动修复时再加入失败候选图，避免多轮修改逐渐改变商品本身。
4. 生图任务进入本地单并发队列；每张候选图会按同一份清单逐项检查要求完成度，并分别检查商品结构、文字品牌、颜色材质、未要求改动、手部/人体、构图、瑕疵和水印。
5. 首图未通过时，只针对未完成的要求自动修复一次。第二张仍不合格就停止。界面展示分数、逐项证据、缺陷位置和尝试记录，供预览、下载模型候选草稿或继续修改。
6. 正式下载和进入 Agent 编辑器要求任务完成且通过模型质检（`MODEL`、`PASSED`），或由人工确认采用并记入审计。本地白底图标为“本地合成 · 未经模型质检”，旧版本标为“历史结果 · 未执行新版自动质检”，默认待人工确认。
7. 失败要求只按五种通用类别累计固定避错规则，不把商品名、品牌、原始提示词或供应商推理带入后续任务；质量记忆、Skill 提案、审批与回滚都可在学习中心审计。

工作台原型未上线。技能清单、任务表、审核栏和设计版本原型的内存接口仅供兼容测试，已在 API 文档标为弃用。

当前范围限于商品图生成与修改、自动质检与修复、白底图、DesignKit 商品套图、轻量编辑器和学习中心。视频、模特试穿、A+ 详情页、SKU 变体、模板中心、账号与计费、团队权限、企业微信登录、品牌素材库、独立抠图模型、云存储和多供应商路由均在范围之外。

## Windows 免命令使用

首次安装后，在 `scripts` 文件夹中右键 `Install-DesktopShortcuts.ps1`，选择“使用 PowerShell 运行”。桌面会出现：

- “造物引擎”：双击后在后台启动 API 和网页，准备好后自动打开浏览器。
- “停止造物引擎”：只停止本项目记录的进程，不删除 `.data` 中的对话、图片或学习记录。

重复双击启动快捷方式不会重复创建服务。运行状态和日志位于 `.runtime`，本地业务数据位于 `.data`。备份时停止造物引擎后复制整个 `.data` 文件夹即可。

快捷方式通过 Windows 用户目录里的固定启动器打开项目。已登记的项目目录被移走时，启动器会尝试找回桌面的 `造物引擎` 文件夹。搬到其他目录或改名后，可在新目录运行一次 `scripts/Install-DesktopShortcuts.ps1` 重新登记。找不到项目或者启动失败时，会显示错误并写入 `%LOCALAPPDATA%\CreationEngine\DesktopLauncher\launcher-error.log`。

`scripts/Test-DesktopShortcuts.ps1` 会在临时目录回归验证搬迁。加 `-VerifyInstalled` 可检查当前桌面的两枚快捷方式。已知故障和修复记录见 [Bug 文档](docs/BUG_LEDGER.md)。

## 火山方舟配置

在 Windows“编辑账户的环境变量”中设置所需的用户变量，再重新双击启动。地址和模型的默认值以 `services/api/app/config.py` 为准。

- `ARK_AGENT_API_KEY` 用于 Agent 规划和视觉质量复核。
- `ARK_AGENT_BASE_URL` 默认是 `https://ark.cn-beijing.volces.com/api/v3`。
- `ARK_AGENT_MODEL` 默认是 `doubao-seed-evolving`。
- `ARK_IMAGE_API_KEY` 用于图片生成。
- `ARK_IMAGE_BASE_URL` 默认是 `https://ark.cn-beijing.volces.com/api/v3`。
- `ARK_IMAGE_MODEL` 默认是 `doubao-seedream-5-0-pro-260628`，也可以配置为 Seedream 推理接入点 ID。
- `ARK_API_KEY` 是共享凭证兼容项。每条链路优先读取自己的专用 Key，专用 Key 为空时才读取共享 Key。
- `CREATION_ENGINE_DATA_DIR`（可选）：自定义数据目录。
- `CREATION_ENGINE_DATABASE_PATH`（可选）：自定义 SQLite 文件路径。

网页的能力接口只显示“是否已配置”和模型 ID，不返回密钥。`.env.example` 只提供变量名与非敏感默认值，真实 Key 不应写进项目文件。

## DesignKit 商品套图

从首页进入“美图商品套图”，也可以直接打开 `/designkit`。上传一张商品原图，填写卖点与风格，选择平台、市场、语言和画幅。任务提交到美图开放平台，返回的图片保存到本机。任意一张成图的编辑入口都会打开套图编辑器，可以切换页面。每页的编辑版本和待审核状态保存在当前浏览器。成图支持下载草稿和确认采用后正式下载。

启动 API 前可通过本机用户环境变量 `DESIGNKIT_OPENCLAW_AK` 配置美图开放平台 Token。也可以在页面点击“设置美图 Token”。页面填写的 Token 只保存在 API 进程内存中，仅本次运行有效，重启后需要重新填写或从环境变量读取。 [美图开发者页面](https://www.designkit.cn/openclaw)

套图入口通过文字描述风格，接收单张商品原图。最终成图由人工确认采用，生成费用由美图账户承担。
套图逐步返回时会先显示已保存的图片。上游尚未提供足够的完成信息时，可以继续查询原任务。

## 费用行为

- 普通历史查询和本地学习评测不调用付费模型。
- 一次明确生图回合最多创建一个付费图片任务；该任务最多生成两张候选图（首图 + 唯一一次自动修复），图片队列并发固定为 1。
- 每张候选图最多执行一次自动视觉复核，单个任务的上限为 2 次 Seedream 生图和 2 次质量复核。对话中的 Agent 可以在受控工具回合中继续处理工具结果。
- Provider 失败、余额不足、质检服务异常或服务重启都不会自动重试；必须由用户再次明确要求。
- 自动化测试使用本地假 Provider，不会联系火山方舟。
- 每次真实付费验收都须显式传入 `-AllowPaidCall`。验收脚本使用 Seedream 的 1K 图片规格和上述质量门。

## 自我更新与人工审批边界

学习中心位于 `/learning`。

学习中心记录明确的非敏感偏好以及归入固定类别的质检缺陷。Agent 没有返回结构化反思时，系统可从用户消息识别长期画幅和不出现人物的要求。Skill 提案需要可核查的用户证据。生图失败学习使用固定的 `TEXTURE_DETAIL`、`SCENE_COLOR`、`COMPOSITION_LAYOUT`、`DETAIL_CLEANUP`、`OTHER` 类别及对应规则。

仅 `prompt_overlays`、`default_aspect_ratio`、`route_defaults` 三类低风险声明式变更，在固定回归通过、成功率不降、成本不增后可自动进入 CANARY。

必须人工批准：模型或工具变更、代码变更、新外部数据源、提高分辨率/张数/并发/重试、增费、数据保留与部署配置变化、真实付费 A/B。

永久禁止智能体修改：审批规则、审批人、预算硬上限、工具白名单、密钥、安全规则和审计记录。HTTP API 也不提供这些修改入口。

完成灰度观察后，向 `scripts/Complete-Canary.ps1` 提交候选版本 ID 和实际评测指标。达标的候选会激活，未达标的会退役并保留有效的上一版本。

## 开发与免费验证

依赖要求：Node.js 24、pnpm 11、Python 3.9+。

在单独的 PowerShell 终端运行验证，后端测试使用系统临时目录中的独立数据库。

```powershell
pnpm install
$verificationRoot = Join-Path ([IO.Path]::GetTempPath()) "creation-engine-tests-$([guid]::NewGuid().ToString('N'))"
$env:CREATION_ENGINE_DATA_DIR = $verificationRoot
$env:CREATION_ENGINE_DATABASE_PATH = Join-Path $verificationRoot "tests.sqlite3"
$env:PYTHONPATH="services/api"
python -m unittest discover -s services/api/tests -v
pnpm test
pnpm lint
pnpm typecheck
pnpm build
```

免费两轮端到端回归：

```powershell
& .\scripts\Test-AgentWorkflow.ps1
```

免费回归在系统临时目录中创建独立数据库，在专用 API 进程中启用假 Provider，验证上传、生成、继续修改、父子版本、服务重启和历史恢复。

接受上文费用上限后，可用以下命令执行真实付费验收。

```powershell
& .\scripts\Test-ArkAgentAcceptance.ps1 -AllowPaidCall
```

验收报告只记录请求 ID、任务 ID、耗时和本地结果路径，位于 `.data/acceptance-last.json`，不记录凭据。
