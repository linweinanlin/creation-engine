# 火山方舟生图智能体设计

## 意图

把“造物引擎”从可点击原型推进为真正可用的生图智能体。首版不追求一次性复制美图设计室全部工具，而是先建立它最核心的 Agent 交互形态：用户用自然语言和图片表达目标，智能体理解上下文、自主选择经过授权的工具、执行真实火山方舟生图，并支持围绕上一张结果继续修改。

本切片以“真实智能体完成两轮图片创作”为完成标准，不以新增菜单、静态示例、前端伪任务或普通上传表单为完成标准。

## 已确认的产品边界

### 目标

- 以聊天界面作为主要入口，支持文字与 JPEG、PNG、WebP 图片附件，单文件最大 30MB。
- 使用火山方舟 Agent 模型理解多模态消息、维护多轮上下文并发起函数工具调用。
- 默认 Agent 模型为 `doubao-seed-evolving`，可通过 `ARK_AGENT_MODEL` 覆盖。
- 使用 Seedream 执行真实图生图；默认图像模型为 `doubao-seedream-5-0-pro-260628`，可通过 `ARK_IMAGE_MODEL` 覆盖。
- 首版提供五个受控工具：商品场景图、基于上一结果修改、白底精修、失败重试、历史查询。
- 对话、消息、附件、工具调用、任务状态与图片结果持久化；刷新和服务重启后不丢失。
- 提供排队、生成中、已完成、失败四种真实任务状态。
- 完成结果支持预览、下载、继续对话修改和进入现有编辑器。
- 根据明确反馈与任务结果形成长期记忆，复盘任务并生成可评测、可审批、可回滚的 Skill 新版本。
- 在不增加费用、不扩大权限且离线评测通过时，允许自动激活低风险提示词与路由策略更新。
- 自动化测试不调用付费模型；最终验收允许一次 Agent 规划调用和一次真实 `1K` Seedream 生图调用。

### 非目标

- 首版不实现美图设计室全部技能、工具、模板和商业体系。
- 不实现账号登录、会员、美豆、计费、团队和权限系统。
- 不实现视频生成、商品套图批量编排、A+详情页、PPT 或模板中心。
- 不单独执行智能抠图；商品图直接作为 Seedream 参考图。独立抠图与主体修复留到后续阶段。
- 不部署 PostgreSQL、Redis、Temporal、Celery 或云对象存储。
- 不训练或修改火山方舟基础模型权重；“自我更新”仅作用于记忆、提示词、策略、Skill 与经审批的工具代码。
- 不承诺模型百分之百保留商品结构、包装文字与颜色；界面必须提示用户人工核对。

### 反目标

- 不把固定关键词路由、普通表单提交或单次 API 包装称为智能体。
- 不允许点击发送后只在 React 状态中伪造任务。
- 不允许静态样例图或本地动画冒充模型生成结果。
- 不允许 Agent 直接访问任意函数、文件路径、模型参数或外部 URL。
- 不允许 Agent 在一个用户回合中反复调用付费生图工具。
- 不允许 Agent 修改审批规则、预算上限、工具白名单、审计记录或自身权限。
- 不允许 Agent 未经审批自动部署工具代码、切换模型、接入新数据源或增加付费调用。
- 不允许 API Key 进入浏览器、SQLite、快捷方式、日志或 Git。
- 不依赖方舟 24 小时临时 URL 保存历史；图片必须及时保存到本地。
- 真实模型失败时不得回退到假结果。

## 方案比较

### 方案一：表单包装成“智能体”

用关键词判断后直接调用生图接口。实现最少，但没有模型规划、函数调用或多轮上下文，本质仍是普通表单，因此淘汰。

### 方案二：自托管工具调用智能体（采用）

应用自己保存会话和业务状态，调用火山方舟对话模型进行多模态理解和函数调用，再由后端执行白名单工具。该方案既有真实 Agent 决策，又能严格控制费用、参数、数据与错误处理，最适合当前本地单用户产品。

### 方案三：火山方舟托管 Agent

在方舟平台配置 Agent 和 Tools，由平台管理会话与执行。它适合后续接入更多方舟原生能力，但当前会增加控制台配置、版本同步和本地调试成本，因此暂不采用。

## 技术选择

- 后端沿用 FastAPI 和 Python 3.9。
- 使用官方 `arkruntime` Python SDK，基础地址为 `https://ark.cn-beijing.volces.com/api/v3`。
- Agent 大脑使用方舟 Chat API 的多模态消息与函数调用。
- Agent 默认模型使用 `doubao-seed-evolving`；图像工具默认使用 Seedream 5.0 Pro。
- SQLite 保存会话与任务；媒体文件保存在仓库根目录 `.data/`，该目录由 Git 忽略。
- 参考图片以 `data:image/<format>;base64,...` 传给方舟。
- Seedream 使用 `response_format="b64_json"`，响应收到后立即解码并持久化。
- 图片生成由应用内有界线程池执行，首版真实生图并发数为 1。
- 反思候选由每次既有 Agent 回复同时产出，离线评测由低优先级本地任务执行，默认不增加模型调用；本地服务未运行时不宣称仍在持续学习。
- 前端沿用 Next.js，通过轮询更新任务，不在首版引入 WebSocket 或 SSE。

## 什么构成“智能体”

首版必须同时满足以下条件：

1. Agent 模型看到当前用户消息、相关附件和会话上下文。
2. Agent 可以先追问缺失信息，也可以选择一个白名单工具。
3. 工具参数由模型提出，但必须通过后端 JSON Schema 和业务规则校验。
4. 后端执行工具并把结构化结果关联到工具调用记录。
5. 后续用户消息能够引用上一轮生成结果，而不是要求重新上传。
6. Agent 的自然语言回复、工具调用、任务和图片结果均持久化。
7. 没有可执行工具时，Agent 明确说明能力边界，不编造完成状态。

## 用户流程

### 首轮生成

1. 用户新建会话，上传商品图并输入“做一张暖色浴室场景的香氛商品图”等自然语言需求。
2. 前端立即展示用户消息与附件，并发送到后端。
3. Agent 读取图片和文字；如果缺少关键要求，可先提一个澄清问题。
4. 需求足够明确时，Agent 调用 `generate_product_image`。
5. 后端校验工具参数，创建 `QUEUED` 图片任务并返回工具结果。
6. Agent 回复“已开始生成”，前端在对话中展示真实任务卡片。
7. worker 调用 Seedream，保存结果并把任务改为 `COMPLETED`；失败则改为 `FAILED`。
8. 前端轮询更新同一任务卡片，成功后展示图片、下载和继续修改入口。

### 多轮修改

1. 用户在同一会话输入“背景换成冷色科技风，商品再大一点”。
2. Agent 从会话中识别最近一次成功结果，调用 `edit_previous_image`，不得要求用户重复上传。
3. 后端以最近结果图作为 Seedream 参考图，创建新任务，并通过 `parent_generation_id` 形成版本链。
4. 新旧结果都保留；用户可以继续修改或回看任意版本。

### 白底精修与失败恢复

- 用户要求白底图时，Agent 调用 `create_white_background`，使用固定业务约束补充提示词。
- 任务失败后，Agent 解释经过清理的失败原因；只有用户明确要求重试时才调用 `retry_generation`。
- 用户询问“我之前生成了什么”时，Agent 调用 `list_generation_history` 并根据真实记录回答。

## Agent 工具

### `generate_product_image`

输入：

- `input_asset_id: string`：必须属于当前会话且为用户上传图片。
- `prompt: string`：经过 Agent 整理的生成要求，长度 1 至 2000 字符。
- `aspect_ratio: "1:1" | "3:4" | "4:3" | "16:9" | "9:16"`。

输出：`generation_id`、`status`、`model`。

### `edit_previous_image`

输入：

- `source_generation_id: string`：必须属于当前会话且状态为 `COMPLETED`。
- `instruction: string`：本轮修改要求，长度 1 至 2000 字符。
- `aspect_ratio`：可选；缺省时沿用来源任务。

输出：新的 `generation_id`、`parent_generation_id`、`status`。

### `create_white_background`

输入：

- `input_asset_id: string`：必须属于当前会话。
- `instruction: string | null`：可选的质感、阴影或构图要求。

后端在用户要求之外强制加入“纯白背景、保留商品结构与包装信息、电商主图构图、自然接触阴影”等业务约束。

### `retry_generation`

输入：`generation_id: string`，必须属于当前会话且状态为 `FAILED`。

输出：新的任务 ID，并通过 `parent_generation_id` 指向失败任务。重试不会覆盖原记录。

### `list_generation_history`

输入：`limit: integer`，范围 1 至 20。

输出：当前会话的真实任务摘要，不返回本地磁盘路径。

## Agent 执行约束

- 每条用户消息最多执行 3 次非计费工具调用和 1 次付费图片工具调用。
- 一个回合一旦创建图片任务，Agent 必须停止继续调用其他付费图片工具。
- 工具调用必须匹配服务端白名单和 JSON Schema；未知工具或额外字段直接拒绝。
- Agent 不得指定 API Key、基础地址、本地路径、模型 ID、输出文件名或线程参数。
- Agent 提出的提示词与源图由后端重新验证；任何会话外资源引用均拒绝。
- 前端为每条用户消息生成 `client_request_id`；数据库唯一约束确保重发不会重复产生模型费用。
- 工具执行异常以结构化错误返回 Agent，但传给用户和日志前必须清除密钥、请求头和本地绝对路径。
- Agent 模型未返回合法工具调用时，只保存自然语言回复，不创建图片任务。

## 自我更新与长期学习

### 可更新对象

- **用户记忆**：用户明确表达的品牌、风格、比例、颜色、构图和禁用元素偏好。
- **任务经验**：生成成功、失败、下载、重试、继续修改和明确评分形成的结构化信号。
- **提示词策略**：不同任务类型的系统提示词片段、约束顺序和商品保真要求。
- **工具路由策略**：何时生成、何时修改上一张、何时追问、何时拒绝执行。
- **Skill 版本**：一组带版本号的提示词、参数默认值、路由规则和适用条件。

基础模型权重、API 权限、工具代码、费用上限和审批边界不属于可自动更新对象。

### 记忆写入

- 用户明确说“以后都用 3:4”“不要出现人物”等内容，可自动写为 `EXPLICIT` 长期记忆。
- 下载、重试、修改或评分属于行为信号，只能作为 `OBSERVED` 候选经验，不能直接推断为永久偏好。
- 涉及个人敏感信息、密钥、账号、财务或第三方数据的内容不得写入学习记忆。
- 每条记忆保存来源消息、置信度、适用范围和创建时间；用户可查看、编辑、停用和删除。
- 发生冲突时，以最新的明确用户指令为准；行为推断不得覆盖明确偏好。

### 反思循环

1. 任务完成或失败后记录结构化结果，不立即修改生产 Skill。
2. 用户评分、下载、重试或发起修改后，创建一次反思输入。
3. Agent 在既有工具结果回复中同时产出结构化反思元数据，总结成功因素、失败原因和可验证的改进假设，不为此额外调用模型。
4. 假设生成新的 `DRAFT` Skill 版本或记忆候选，不覆盖当前版本。
5. 评测器使用历史任务、固定回归样例和假 provider 对新旧版本进行对比。
6. 策略引擎依据风险等级决定自动激活、提交审批或拒绝。
7. 激活后保留旧版本和回滚点；运行指标下降时自动回滚。

### 人工审批边界

#### 自动执行

- 写入和更新明确的非敏感用户偏好。
- 生成反思、改进假设、Skill 草稿和离线评测报告。
- 更新不会增加费用或权限的任务经验统计。

#### 满足条件后自动激活

仅提示词片段、参数默认值和工具路由策略可以自动激活，并且必须同时满足：

- 没有新增工具、模型、外部数据源或网络目标。
- 不增加单任务最大模型调用次数、并发数、分辨率或预算。
- 固定安全回归全部通过。
- 历史评测的成功率不下降，成本估算不增加，关键失败率不升高。
- 新版本先进入小范围 `CANARY`；异常时自动回滚到上一 `ACTIVE` 版本。

#### 必须由用户批准

- 新增、删除或修改工具代码。
- 切换 Agent 或图片模型、提高分辨率、增加生成张数、并发或重试次数。
- 引入新的外部 API、数据源、云存储或发布目标。
- 修改费用策略、数据保留规则、安全规则或部署配置。
- 使用真实付费模型执行 A/B 评测。
- 启用额外的定时 Agent 反思调用或提高自动反思调用频率。

#### 永久禁止自动执行

- 读取、输出或迁移密钥。
- 修改审批策略、审批人、预算硬上限、工具白名单或审计机制。
- 删除或改写审计记录与历史 Skill 版本。
- 绕过安全校验、用户确认或费用限制。
- 未评测直接把生成代码部署到正在运行的产品。

### Skill 生命周期

Skill 版本状态为：

`DRAFT -> EVALUATING -> PENDING_APPROVAL | CANARY -> ACTIVE -> RETIRED`

- 高风险版本从 `EVALUATING` 进入 `PENDING_APPROVAL`，只有用户批准后才能进入 `CANARY`。
- 低风险版本评测通过后可自动进入 `CANARY`。
- 同一 Skill 只能有一个 `ACTIVE` 版本。
- `CANARY` 或 `ACTIVE` 版本触发回归阈值时自动变为 `RETIRED`，上一稳定版本恢复为 `ACTIVE`。
- Skill 代码内容不可由 Agent 直接执行；首版 Skill 仅包含声明式 JSON 配置、提示词和允许枚举值。

### 变更卡片

需要审批时，界面必须展示：

- 学到了什么以及来源证据。
- 准备修改的 Skill、字段与新旧差异。
- 历史评测集、成功率、失败率和成本估算。
- 风险等级、权限或费用变化。
- 激活方式、观察窗口和回滚版本。

用户可以批准、拒绝或要求继续评测。审批动作与操作者写入不可变审计事件。

## 数据模型

### `agent_sessions`

- `id`、`title`、`created_at`、`updated_at`。

### `agent_messages`

- `id`、`session_id`、`role`、`content`、`client_request_id`、`created_at`。
- `role` 取 `USER | ASSISTANT | TOOL`。
- `client_request_id` 对用户消息唯一，用于幂等。

### `assets`

- `id`、`session_id`、`kind`、`media_type`、`original_name`、`opaque_name`、`size_bytes`、`created_at`。
- `kind` 取 `UPLOAD | GENERATION`。

### `tool_calls`

- `id`、`session_id`、`message_id`、`tool_name`、`arguments_json`、`result_json`、`status`、`created_at`、`completed_at`。
- 只保存清理后的参数和结构化结果。

### `generation_jobs`

- `id`、`session_id`、`tool_call_id`、`source_asset_id`、`parent_generation_id`。
- `prompt`、`status`、`model`、`aspect_ratio`、`size`、`output_format`。
- `output_asset_id`、`error_code`、`error_message`。
- `created_at`、`updated_at`、`completed_at`。
- `status` 取 `QUEUED | RUNNING | COMPLETED | FAILED`。

### `memory_items`

- `id`、`scope`、`key`、`value_json`、`source_type`、`source_message_id`、`confidence`、`enabled`、`created_at`、`updated_at`。
- `source_type` 取 `EXPLICIT | OBSERVED`；只有 `EXPLICIT` 可直接影响默认偏好。

### `skill_versions`

- `id`、`skill_name`、`version`、`status`、`config_json`、`parent_version_id`、`risk_level`、`created_at`、`activated_at`。
- `(skill_name, version)` 唯一；同一 Skill 只能存在一个 `ACTIVE` 版本。

### `improvement_proposals`

- `id`、`skill_version_id`、`summary`、`evidence_json`、`cost_delta`、`permission_delta_json`、`approval_required`、`decision`、`created_at`、`decided_at`。

### `evaluation_runs`

- `id`、`skill_version_id`、`baseline_version_id`、`dataset_version`、`metrics_json`、`passed`、`created_at`、`completed_at`。
- 评测数据只引用本地历史记录和固定样例；真实付费 A/B 必须另行审批。

### `audit_events`

- `id`、`event_type`、`actor_type`、`actor_id`、`target_type`、`target_id`、`payload_json`、`created_at`。
- 仅追加，不提供更新或删除接口。

## 后端 API

- `GET /api/v1/capabilities/agent`：返回 Agent 与生图能力是否配置、默认模型和上传限制，不返回密钥。
- `POST /api/v1/agent/sessions`：创建会话。
- `GET /api/v1/agent/sessions`：返回最近会话。
- `GET /api/v1/agent/sessions/{session_id}`：返回会话、消息、工具调用和任务卡片数据。
- `POST /api/v1/agent/sessions/{session_id}/messages`：multipart 提交 `content`、`clientRequestId` 和可选图片附件；返回新消息、Agent 回复和新任务。
- `GET /api/v1/generations/{generation_id}`：轮询任务状态。
- `GET /api/v1/generations`：按会话或全部历史查询。
- `GET /media/{opaque_name}`：只读取数据库登记的媒体文件。
- `GET /api/v1/learning/memories`：查看长期记忆。
- `PATCH /api/v1/learning/memories/{memory_id}`：用户编辑、启用或停用记忆。
- `DELETE /api/v1/learning/memories/{memory_id}`：用户删除单条学习记忆并追加审计事件。
- `GET /api/v1/learning/proposals`：查看改进建议、评测和风险。
- `POST /api/v1/learning/proposals/{proposal_id}/approve`：批准高风险 Skill 版本进入灰度。
- `POST /api/v1/learning/proposals/{proposal_id}/reject`：拒绝建议并保存理由。
- `POST /api/v1/learning/skills/{skill_name}/rollback`：用户回滚到指定稳定版本。
- 不提供修改审批边界、预算硬上限或删除审计事件的 Agent API。

## Agent 编排

1. 后端保存用户消息与附件。
2. 组装系统指令、有限会话历史、当前附件和工具定义。
3. 调用方舟 Chat API；首版不暴露通用代码执行、网页、文件或 MCP 工具。
4. 若模型回复自然语言，保存并返回。
5. 若模型回复工具调用，逐项校验；只有一个付费图片工具可进入执行。
6. 执行本地工具，保存 `tool_calls` 和 `generation_jobs`。
7. 将结构化工具结果回传模型，生成面向用户的简短回复。
8. 图片 worker 完成后更新任务；前端轮询，不额外自动触发 Agent 调用。

应用启动时，遗留的 `QUEUED` 和 `RUNNING` 任务标记为 `FAILED/INTERRUPTED`，允许用户在对话中要求重试。首版不自动恢复付费任务，防止重启后重复扣费。

## 前端结构

- 首页主体改为 Agent 对话区，不再把演示任务表作为主要工作流。
- 左侧显示新建会话与最近会话；中间显示消息、附件和嵌入式任务卡片。
- 输入区支持拖拽/选择图片、缩略图、删除附件和发送。
- 未配置方舟能力时，发送按钮禁用并显示配置说明；不提供浏览器密钥输入框。
- 任务卡片根据真实状态显示排队、生成中、失败或结果图。
- 成功卡片提供下载、继续修改和进入编辑器；失败卡片提供“让智能体重试”。
- 继续修改通过新的用户消息完成，不提供绕过 Agent 的隐藏直接调用。
- 编辑器读取真实 `output_asset_id`，替换固定样例图；Canvas 导出使用匿名跨域图片加载。
- FastAPI 仅允许 `http://localhost:3000` 与 `http://127.0.0.1:3000` 跨域访问 API 和媒体。
- 增加“学习中心”：展示记忆、Skill 版本、改进提案、评测指标、审批和回滚。
- 每个 Agent 回复可显示使用的 Skill 版本；用户可追溯某张图由哪个版本生成。

## 安全与成本控制

- `ARK_API_KEY` 只从后端进程环境读取。
- `ARK_AGENT_MODEL` 默认 `doubao-seed-evolving`；`ARK_IMAGE_MODEL` 默认 `doubao-seedream-5-0-pro-260628`。
- 上传同时校验 MIME、扩展名、大小和图片可解码性。
- 媒体文件名为 UUID，所有读取先查数据库，拒绝目录穿越。
- 用户发送明确生图或修改要求即视为本回合一次生成授权；Agent 不再弹二次确认，但界面持续显示会产生模型费用。
- 并发数为 1；同一用户消息最多创建一个付费任务。
- 自动化测试全部使用假 Agent 和假图片 provider。
- 最终真实验收只执行一次 Agent 规划和一次 `1K` 图片生成；多轮修改能力通过假 provider 自动化测试验证，避免验收产生第二次图片费用。
- 自我评测默认只使用已有历史与固定样例，不得以“学习”为理由偷偷调用付费模型。
- 审批策略、费用硬上限和工具白名单由静态服务端配置定义，不作为 Agent 可调用工具或可编辑 Skill 内容。

## 错误处理

- 缺少密钥：能力状态显示未配置，消息提交返回可读错误。
- Agent 模型不可用或无权限：保存失败的 Assistant 系统消息，不创建图片任务。
- Agent 返回非法工具或参数：拒绝执行并保存 `INVALID_TOOL_CALL`，不产生图片费用。
- 图片格式或大小错误：模型调用前返回 `400`。
- Seedream 鉴权、权限、余额、限流或服务错误：任务标记失败，保存平台请求 ID 和清理后的说明。
- Seedream 返回无图片或损坏 Base64：任务失败，不创建空白素材。
- 本地保存失败：任务失败并保留原始上传，不以临时 URL 作为成功结果。
- UI 轮询失败：任务保持服务端真实状态，重新加载会话后继续显示。

## 测试与验收

### Agent 测试

- 多模态用户消息被正确传给假 Agent provider。
- Agent 可以先回复澄清问题而不创建任务。
- 合法 `generate_product_image` 调用创建一个真实任务记录。
- 同一用户消息的重复提交不创建第二个任务。
- 未知工具、越权资源、额外参数和第二次付费调用被拒绝。
- 工具结果回传后生成并保存 Assistant 回复。
- 第二轮“修改上一张”选择当前会话最近成功结果并建立版本链。

### 存储与 API 测试

- 会话、消息、附件、工具调用和任务在重启后保留。
- 中断任务在启动恢复时变为 `FAILED/INTERRUPTED`。
- 上传合法格式成功；错误 MIME、空文件、超过 30MB 和目录穿越失败。
- 历史记录按时间排序并隔离会话。
- 媒体接口只返回数据库登记文件。

### 图片 provider 测试

- 请求包含正确模型、Base64 Data URL、提示词、比例、输出格式和单图限制。
- 成功 Base64 被解码并保存。
- 鉴权、限流、余额、无图响应和损坏 Base64 均产生可读失败状态。
- 自动化测试不得发出真实网络调用。

### 前端测试

- 创建/切换会话、添加附件、发送消息和幂等 ID。
- 澄清回复、工具调用卡片、轮询、成功结果和失败提示。
- 下载、继续修改、重试和编辑器入口。
- 页面刷新后从服务端恢复对话和图片，不依赖演示数据。

### 自我更新测试

- 明确偏好自动写入且可查看、停用和删除；行为信号不会覆盖明确偏好。
- 反思只创建 `DRAFT` 版本，不覆盖 `ACTIVE`。
- 低风险提示词版本只有在安全回归、成功率和成本条件全部满足后进入 `CANARY`。
- 模型切换、工具代码、外部数据和费用增加始终进入 `PENDING_APPROVAL`。
- Agent 无法修改审批边界、预算硬上限、工具白名单或审计事件。
- 审批、拒绝、激活和回滚均追加审计事件。
- 灰度指标下降触发自动回滚，并保留失败版本与评测记录。

### 回归与真实验收

- 保持现有领域测试、lint、类型检查、生产构建和桌面启停通过。
- 真实验收使用仓库现有商品样图和用户已授权的方舟账户。
- 用户发送自然语言需求；真实 Agent 调用 `generate_product_image`；Seedream 生成一张 `1K` 图片。
- 结果保存后刷新页面仍存在，可下载并进入编辑器。
- 用户明确表达一条风格偏好后，学习中心出现可追溯的长期记忆；一次离线反思生成 Skill 草稿和评测报告，但不额外调用付费图片模型。
- 验收过程中不得输出 API Key；只报告模型、请求 ID、任务 ID、耗时和结果路径。

## 后续复刻路线

首版智能体稳定后，再以新工具逐步扩展美图设计室能力：智能抠图与主体修复、一次生成多张商品套图、A+详情页、海报、模特试穿、视频生成、模板、云端存储、账号、团队和计费。每个新增入口必须对应一个真实可执行工具，禁止再次用静态卡片代替能力。
