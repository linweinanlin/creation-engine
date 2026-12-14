# 交给 Codex 的实施提示词

> 复制下面整段内容作为 Codex 的任务输入。工作目录已包含仓库。

---

你是 Codex，在 `C:/Users/12568/Desktop/造物引擎` 中实施一次「已复制功能完善」。

先读 `docs/已复制功能完善方案.md`，把它作为事实依据和问题编号来源（G1–G16 为逻辑缺口，E1–E6 为体验不一致，S1–S13 为功能清单，第 4.5 节为验收标准）。不要重新做范围调研，不要凭印象猜实现。

## 一、硬约束

1. 工作目录：`C:/Users/12568/Desktop/造物引擎`。所有改动都在这个仓库内。
2. 范围仅限已复制功能（Agent 生图 / 双参考 / 质检修复 / 白底 / DesignKit 套图 / 轻量编辑器 / 学习中心）。**不要**实现视频、模特试穿、A+ 详情页、SKU 变体、模板中心、账号 / 美豆计费 / 团队权限、企业微信登录、品牌素材、独立抠图模型、云存储、多供应商路由。不要给未挂载的工作台原型接真实生成能力。
3. 不要删除或修改 `.data/` 下任何文件；数据库变更必须幂等迁移，保留历史会话、图片、学习记录。
4. 不要改 `services/api/app/config.py` 的生产默认值；以它为单一事实源，改 README 和 `.env.example` 去对齐。
5. 不要运行 `scripts/Test-ArkAgentAcceptance.ps1`（付费验收），也不要任何真实付费调用。所有测试使用假 provider。
6. 每项修改先写失败测试，再改实现（项目惯例）。不要新增第三方依赖；PIL / cv2 已在后端可用，感知哈希等用现有依赖实现。
7. UI 文案保持简体中文。新增或修改 API 时，同步更新 `packages/contracts/src/index.ts`、`apps/web/lib/*-api.ts` 和对应测试。
8. 按 P0 → P1 → P2 顺序实施，每完成一档跑一次全量验证。若某项与现有架构冲突，选择最小侵入方案并在最终报告说明，不要静默跳过。

## 二、P0：交付可信度（先做，做完跑全量测试）

### P0-1 统一交付门与质检语义（S1）

- 消除 `generations.py::_run_local_white`（约 441–462 行）自造 `passed=True, score=100` 的假质检报告。新增 `generation_jobs.quality_source` 列，枚举 `MODEL | LOCAL | LEGACY`，幂等迁移；新任务由 worker 赋值，历史行写 `LEGACY`。本地白底不再标记为模型质检通过；LEGACY 图片沿用"历史结果 · 未执行新版自动质检"表述，默认不可直接下载。
- 把下载 / 编辑入口判定收敛到 `repositories.py::is_deliverable_asset` 一处，供 `routes/media.py`、`agent-api.ts`、`GenerationCard.tsx` 共用：`quality_source=MODEL && quality_status=PASSED`，或经审计的人工采用。前端按钮门控必须和服务端一致，不能只靠隐藏按钮。
- `generations.py:206-209`：促销背景缓存分支首检失败后不要直接 `_fail_review` 返回，补上规格承诺的第二次修复；若确实不可修复，写入明确的 `error_code` / `error_message`，不要静默跳过。
- `generations.py:325-328`：复检通过时不要用 `generation.provider_request_id`（首图请求 ID），改用本次复检自己的 `provider_request_id`，保证审计归属正确。
- `prompt_policy.py::build_repair`（约 86–102 行）：把 `PARTIAL` 从 `FAIL` 中拆出，已通过的部分要冻结，不要重新生成。
- `quality.py` 的重复图检测（约 339–361 行）目前只比字节，补一个感知哈希 / 降采样比较，拦截轻微修改的复制图。
- `generations.py:286` 失败文案不要直接展示模型 `summary`，改为服务端确定性中文生成：最高严重度原因 + 未完成要求数 + 下一步可修改方向。
- 测试：`test_generations.py`、`test_quality.py`、`agent-api.test.ts`、`agent-workspace.test.tsx` 覆盖本地白底不可冒充、LEGACY 不可下载、促销修复、复检请求 ID、PARTIAL 冻结、复制图拦截。

### P0-2 学习闭环与状态同步（S2、S3）

- `services/api/app/routes/learning.py` 新增 `POST /api/v1/learning/skills/{skill_name}/canary/complete`，调用已有的 `LearningService.complete_canary()`，指标不达标时执行 `RETIRED` 并恢复上一 `ACTIVE`。提供 `scripts/Complete-Canary.ps1` 便于人工或定时调用；不要引入常驻调度器。
- `LearningService.approve()`（`learning/service.py:319` 起）校验 `approval_required`，不能仅凭 `decision == PENDING_APPROVAL` 放行。
- `LearningCenter.tsx:43,46-48`：approve / reject / rollback 成功后重读 `loadLearning()` 更新 `data`，不能只弹提示；同时把 `riskLevel` / `decision` / `status` 本地化为中文。
- 反思来源不再依赖非标准字段 `learning_observations` 作为唯一入口（`providers/ark.py:144`、`learning/service.py:251-265`）：当 observations 为空时，从用户消息中的显式表达（如"以后都用 3:4""不要出现人物"）确定性抽取 `EXPLICIT` 记忆；质量问题继续走已有的 `record_quality_failure` 白名单路径。**不要伪造 Skill 提案**；若没有确定性证据就不生成提案，并在学习中心 UI 诚实标注"当前仅确定性质量学习可用"。
- `learning/service.py:272` 的敏感过滤同时检查 key 和 value，并覆盖中文"密码 / 账号 / 密钥 / 财务"等词。
- 测试：`test_learning.py`、`test_learning_api.py`、`learning-center.test.tsx` 覆盖灰度入口、指标回滚、approval_required、UI 刷新、无 observations 时的显式偏好写入、敏感 value 过滤。

### P0-3 范围裁定：下线未挂载的工作台原型（S4）

- 删除 `apps/web/components/dashboard/`、`apps/web/lib/sample-data.ts`、`apps/web/tests/dashboard.test.tsx`；从 `apps/web/lib/api.ts` 删除 `loadDashboard` 及其在 `apps/web/tests/api.test.ts` 中的测试；确认无引用后清理 `globals.css` 中只服务于该原型的 `.app-shell/.sidebar/.workspace-grid/.task-table/.review-rail` 样式。
- `services/api/app/main.py` 的 8 个内存原型路由保留（测试依赖），加 `DEPRECATED` 注释并在 README 标注"工作台原型未上线，不属于生产功能"。不要删除这些路由，也不要把它们接到真实生成链路。

### P0-4 配置与文档一致性（S5）

- 以 `config.py` 为单一事实源，修正 `README.md:31,35` 和 `.env.example:6,9-10` 的 Agent BaseURL 与图像模型名；清理过期的"一次 Agent + 一张图"费用描述，统一为最坏 2 图 + 2 质检。
- README 补充 DesignKit 入口 `/designkit`、`DESIGNKIT_OPENCLAW_AK` 配置、Token 仅本次运行有效，以及明确的能力边界。

## 三、P1：体验一致性（P0 通过后）

- S6：在 `packages/contracts/src/index.ts` 建立单一状态字典与中文标签，替换 `GenerationCard.tsx`（12 种）、`DesignKitWorkspace.tsx`（6 种）、`LearningCenter.tsx` 的英文原值；前后端共用同一套枚举语义。原工作台的 `TaskTable.tsx` 已在 P0-3 删除，不再重复维护。
- S7：抽一个统一的轮询 hook（例如 `apps/web/lib/usePolling.ts`），让 `AgentWorkspace.tsx:21-22` 和 `DesignKitWorkspace.tsx:67-84` 共用；带 try/catch 错误提示、页面可见性暂停、超时上限。保持 DesignKit 的 10 分钟上限语义。
- S8：`apps/web/app/globals.css:102-115,365-379`：≤760px 不再隐藏 `.agent-sessions`、`.agent-learning-link`；编辑器图层面板改成可打开的抽屉而不是 `display:none`，"保存版本""标记待审核"按钮保留；去掉 `.design-canvas` 的二次 `scale(.62)`。断点收敛为统一集合。
- S9：`EditorWorkspace.tsx` 补齐删除图层、上移 / 下移、旋转、字号输入；套图多个 item 一次载入为多页，启用已有的 `.page-rail` DOM；单图仍走现有单层文档。
- S10：修正 `downloadDesignPng()` 的 Canvas 绘制与 DOM rendering 偏差（文字截断、阴影、边框），导出结果与屏幕人工对照一致；草稿导出仍带"草稿-"前缀。

## 四、P2：稳健性（P1 通过后）

- S11：`routes/agent.py:94-107` 把幂等检查前置到附件保存之前，重复 `clientRequestId` 带文件提交不产生孤立 asset；工具归属校验集中到一个函数，新增工具必须复用。
- S12：`routes/designkit.py:15-18,42` 强制校验 Origin（无 Origin 也拒绝非本机）；明确 Token 重启失效提示；`designkit_suites.py:103` 的 `total` 按累计最大集合计算，避免渐进返回早停；`DesignKitWorkspace.tsx:194` 的"消耗美豆"改为事实文案（费用由美图账户承担），不要再宣称项目内计费。
- S13：`generations.py:269-273`、`quality.py:364-365` 不要吞掉原始异常，日志保留堆栈但用户文案仍清理密钥 / 绝对路径；学习中心审计列表补展示 `targetType/targetId/payload`。补测试：`test_acceptance.py` 覆盖 `acceptance.run()` 的非付费路径、`test_ark_providers.py` 覆盖质检 Provider 的请求协议、前端补一条"真实 HTTP → 解析器 → 组件门控"集成测试。

## 五、全量验证（每档结束都跑，最终必须全绿）

Git Bash 可用：

```bash
PYTHONPATH=services/api python -m unittest discover -s services/api/tests -v
pnpm test
pnpm lint
pnpm typecheck
pnpm build
```

Windows PowerShell 等价命令见 README 第 64-76 行；免费端到端回归 `scripts/Test-AgentWorkflow.ps1` 也必须通过。**不要运行付费验收脚本。**

## 六、最终交付报告

列出：改了哪些文件（按 P0/P1/P2 分组）、每个 G/E 编号的修复状态、新增或修改的测试、全量验证实际输出摘要、仍未解决的事项及原因。不要只说"已完成"，要给出可复核的证据。

---

提示词结束。
