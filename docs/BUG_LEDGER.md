# 造物引擎 Bug 记录

## CE-001 桌面快捷方式在项目搬迁后仍指向旧目录

状态为已修复。记录日期为 2026-11-30。

**现象。** 双击「造物引擎」没有打开页面。「停止造物引擎」也指向同一旧项目目录。

**根因。** 快捷方式的脚本路径和工作目录都保存为项目安装时的绝对路径。旧目录在 `Documents/Codex/2026-11-16/` 下，当前项目位于桌面的 `造物引擎` 文件夹。复现时，Windows PowerShell 在解析 `-File` 时报告旧脚本不存在，应用尚未开始启动。

**修复。** 安装器把启动入口放在 `%LOCALAPPDATA%\CreationEngine\DesktopLauncher`，两枚快捷方式都指向该入口。入口先查登记的目录。登记失效时，会查找桌面的「造物引擎」，校验项目和启动、停止脚本后更新登记。找不到项目或启动失败时会显示说明并写入固定目录的 `launcher-error.log`。移到其他位置或改名后，在新项目目录重新运行安装器即可更新登记。

**防回归。** `scripts/Test-DesktopShortcuts.ps1` 在临时目录生成两枚真实 Windows 快捷方式，移动项目后用原有快捷方式参数验证启动和停止，再验证项目缺失时能写出诊断。参数 `-VerifyInstalled` 检查实际桌面快捷方式和当前项目是否一致。以后验证目录迁移或项目恢复时，覆盖这两项检查和一次已安装入口的冷启动。

**验收。** 原实现的搬迁检查失败，修复后通过。实际桌面两枚快捷方式均指向固定入口。已安装入口冷启动后，首页、DesignKit 和 API 健康检查都返回 HTTP 200，历史会话可读取。第二次启动复用原进程。浏览器已打开造物引擎页面。

## CE-002 质检复检可以无限触发付费请求

状态为已修复。记录日期为 2026-11-30。

**现象。** `POST /api/v1/generations/{id}/retry-quality` 可以反复调用；每次质检异常都会把任务重新写成 `FAILED + QUALITY_REVIEW_ERROR`，没有次数上限。

**根因。** `repositories.py::begin_quality_retry` 只检查状态和错误码，不检查历史复检次数；`generations.py::_quality_error` 又把错误码写回可复检状态。

**修复。** 数据库增加 `quality_retry_count`（上限 1），复检在事务内原子递增；复检开始时清空残留 `quality_score`，错误文案改为"可复检一次"。第三次调用直接返回 409。

**防回归。** `test_generations.py` 覆盖两次质检异常后第三次调用被拒绝、复检次数为 1、最终分数为空。

## CE-003 质检异常状态残留上一轮分数

状态为已修复。记录日期为 2026-11-30。

**现象。** 首轮质检失败写入分数 63，第二轮生图或质检异常后，任务显示"质检未完成"但仍带 63 分，而 `quality_reviews` 只有一条失败报告。

**根因。** 三类异常路径只改状态和错误码，不清空 `quality_score`；前端对 `ERROR` 状态跳过一致性校验。

**修复。** `QualityReviewError`、`ProviderError` 和通用异常路径统一写 `quality_score=None`；复检入口同样清空。

**防回归。** `test_generations.py` 断言异常终态分数为空。

## CE-004 中断任务可人工采用成为正式交付

状态为已修复。记录日期为 2026-11-30。

**现象。** 服务重启后，标记为 `INTERRUPTED` 的任务仍可通过人工采用接口变成可正式下载的图片。

**根因。** `set_generation_adoption()` 只检查任务状态和资产归属，不检查 `error_code`。

**修复。** 明确拒绝 `error_code=INTERRUPTED` 的任务，提示用户重新生成。同时补上"采用后输出资产被替换"时的采用失效与审计事件，避免采用决定漂移到另一张候选图。

**防回归。** `test_generations.py` 覆盖中断任务拒绝采用、替换输出资产后采用时间清空并写入撤销审计。

## CE-005 免费端到端回归脚本在当前 Windows 环境无法解析中文响应

状态为已修复。记录日期为 2026-11-30。

**现象。** `scripts/Test-AgentWorkflow.ps1` 在 `ConvertFrom-Json` 处失败；服务已生成任务，但中文内容变成乱码，JSON 解析报错。

**根因。** Windows PowerShell 5.1 调用外部 `curl.exe` 时，命令参数和输出分别按本机 ANSI 编码传递与解码，UTF-8 中文被当作 GBK 处理。同一环境还同时设置了 `HTTPS_PROXY` 与 `https_proxy`，`Start-Process` 复制环境时因大小写重复键报错。

**修复。** 脚本启动时把控制台输出编码和外部命令参数编码都设为 UTF-8；启动测试 API 前临时移除小写代理变量，子进程启动后恢复。

**验收。** 不做额外手工清理时，脚本直接输出 `Fake Agent workflow passed: delivery gate, dual references, itemized quality evidence, linked edit, restart persistence; no Ark request.`
