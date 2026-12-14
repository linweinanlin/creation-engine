"use client";

import { QUALITY_DEFECT_LABELS, REQUIREMENT_CATEGORY_LABELS, STATUS_LABELS } from "@creation-engine/contracts";
import { ArrowLeft, BookOpen, Check, History, ShieldAlert, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import * as learningClient from "@/lib/learning-api";
import type { LearningMemory, LearningProposal, LearningSnapshot, SkillVersion } from "@/lib/learning-api";

export interface LearningCenterApi {
  loadLearning: typeof learningClient.loadLearning;
  updateMemory: typeof learningClient.updateMemory;
  deleteMemory: typeof learningClient.deleteMemory;
  approveProposal: typeof learningClient.approveProposal;
  rejectProposal: typeof learningClient.rejectProposal;
  rollbackSkill: typeof learningClient.rollbackSkill;
}

const defaultApi: LearningCenterApi = learningClient;
const pretty = (value: unknown) => JSON.stringify(value, null, 2);
const displayValue = (value: unknown) => value !== null && typeof value === "object" ? pretty(value) : String(value);
const memoryScopes = { global: "全局偏好", quality: "质量缺陷", requirement: "要求类别" };
const preferenceLabels = { aspect_ratio: "图片比例", ratio: "图片比例", people: "画面人物" };

function labelFor(labels: Readonly<Record<string, string>>, key: string, fallback: string) {
  return Object.prototype.hasOwnProperty.call(labels, key) ? labels[key] : fallback;
}

type QualityMemoryValue = { defectCode: string; occurrenceCount: number; guidance: string; lastEvidence: string; lastGenerationId: string };
type RequirementMemoryValue = { category: string; occurrenceCount: number; guidance: string; lastGenerationId: string };
const qualityValue = (item: LearningMemory): QualityMemoryValue | null => {
  if (item.scope !== "quality" || !item.value || typeof item.value !== "object") return null;
  const value = item.value as Record<string, unknown>;
  if (typeof value.defectCode !== "string" || typeof value.occurrenceCount !== "number" || typeof value.guidance !== "string" || typeof value.lastEvidence !== "string" || typeof value.lastGenerationId !== "string") return null;
  return value as QualityMemoryValue;
};
const requirementValue = (item: LearningMemory): RequirementMemoryValue | null => {
  if (item.scope !== "requirement" || !item.value || typeof item.value !== "object") return null;
  const value = item.value as Record<string, unknown>;
  if (typeof value.category !== "string" || typeof value.occurrenceCount !== "number" || typeof value.guidance !== "string" || typeof value.lastGenerationId !== "string") return null;
  return value as RequirementMemoryValue;
};

export function LearningCenter({ api = defaultApi }: { api?: LearningCenterApi }) {
  const [data, setData] = useState<LearningSnapshot | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { let active = true; api.loadLearning().then((value) => { if (active) setData(value); }).catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : "无法加载学习中心"); }); return () => { active = false; }; }, [api]);
  const run = async (action: () => Promise<unknown>, message: string, refresh = false) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
      if (refresh) setData(await api.loadLearning());
      setNotice(message);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };
  const toggleMemory = (item: LearningMemory) => void run(async () => { const next = await api.updateMemory(item.id, { enabled: !item.enabled }); setData((current) => current ? { ...current, memories: current.memories.map((entry) => entry.id === item.id ? next : entry) } : current); }, item.enabled ? "记忆已停用" : "记忆已启用");
  const removeMemory = (item: LearningMemory, label: string) => { if (!window.confirm(`确定删除记忆“${label}”吗？`)) return; void run(async () => { await api.deleteMemory(item.id); setData((current) => current ? { ...current, memories: current.memories.filter((entry) => entry.id !== item.id) } : current); }, "记忆已删除"); };
  const approve = (item: LearningProposal) => {
    if (window.confirm("确认批准该提案进入灰度吗？")) {
      void run(() => api.approveProposal(item.id), "提案已进入灰度", true);
    }
  };
  const reject = (item: LearningProposal) => {
    if (window.confirm("确认拒绝该提案吗？")) {
      void run(() => api.rejectProposal(item.id, "用户在学习中心拒绝"), "提案已拒绝", true);
    }
  };
  const rollback = (item: SkillVersion) => {
    if (window.confirm(`确认回滚到 ${item.version} 吗？`)) {
      void run(() => api.rollbackSkill(item.skillName, item.version), `已回滚到 ${item.version}`, true);
    }
  };

  if (!data) return <main className="learning-page"><header><Link href="/"><ArrowLeft size={17} />返回智能体</Link><h1>学习中心</h1></header><p className="learning-loading">{error || "正在读取本地学习记录…"}</p></main>;
  return <main className="learning-page">
    <header><Link href="/"><ArrowLeft size={17} />返回智能体</Link><div><BookOpen size={22} /><h1>学习中心</h1></div><p>技能变更需审批或灰度验证；记忆操作留有审计，智能体不能修改审批边界。</p></header>
    {notice ? <p className="learning-notice" role="status">{notice}</p> : null}{error ? <p className="learning-error" role="alert">{error}</p> : null}
    <section>
      <div className="learning-heading"><div><h2>长期记忆</h2><p>明确表达的长期偏好会保存。质量缺陷和要求类别使用固定避错规则。</p></div><span>{data.memories.length} 条</span></div>
      <div className="memory-grid">{data.memories.map((item) => {
        const quality = qualityValue(item);
        const requirement = requirementValue(item);
        const learned = quality ?? requirement;
        const name = quality ? labelFor(QUALITY_DEFECT_LABELS, quality.defectCode, "其他缺陷")
          : requirement ? labelFor(REQUIREMENT_CATEGORY_LABELS, requirement.category, "其他要求")
            : labelFor(preferenceLabels, item.key, item.key);
        const source = STATUS_LABELS.memorySource[item.sourceType] ?? "来源未知";
        const value = item.key === "people" && item.value === "never" ? "禁止出现人物" : displayValue(item.value);
        const action = item.enabled ? "停用" : "启用";
        return <article className={!item.enabled ? "disabled" : ""} key={item.id}>
          <div><strong>{name}</strong><span>{learned ? `出现 ${learned.occurrenceCount} 次` : source}</span></div>
          {quality ? <div className="quality-memory-detail">
            <p><b>固定规则</b>{quality.guidance}</p><p><b>最近证据</b>{quality.lastEvidence}</p><small>最近任务 {quality.lastGenerationId}</small>
          </div> : requirement ? <div className="quality-memory-detail requirement-memory-detail">
            <p><b>类别学习 · 固定规则</b>{requirement.guidance}</p><small>最近任务 {requirement.lastGenerationId}</small>
          </div> : <pre>{value}</pre>}
          <small>{labelFor(memoryScopes, item.scope, "自定义偏好")} · 置信度 {Math.round(item.confidence * 100)}%</small>
          <footer>
            <button disabled={busy} aria-label={`${action} ${name}`} onClick={() => toggleMemory(item)}>{action}</button>
            <button disabled={busy} aria-label={`删除 ${name}`} onClick={() => removeMemory(item, name)}><Trash2 size={14} />删除</button>
          </footer>
        </article>;
      })}</div>
    </section>
    <section>
      <div className="learning-heading"><div><h2>改进提案</h2><p>当前仅确定性质量学习可用。历史提案仍可查看和处理。</p></div><ShieldAlert size={21} /></div>
      <div className="proposal-list">{data.proposals.map((item) => (
        <article key={item.id}>
          <header>
            <div><strong>{item.summary}</strong><span className={`risk ${item.skillVersion.riskLevel.toLowerCase()}`}>{labelFor(STATUS_LABELS.risk, item.skillVersion.riskLevel, "风险未知")}</span></div>
            <b>{labelFor(STATUS_LABELS.learningDecision, item.decision, "决策未知")}</b>
          </header>
          <p>证据：{item.evidence.map(String).join("；") || "无"}</p>
          <div className="diff-grid"><div><h3>原配置</h3><pre>{pretty(item.baselineConfig)}</pre></div><div><h3>拟变更</h3><pre>{pretty(item.changes)}</pre></div></div>
          <div className="proposal-metrics"><span>费用变化：{item.costDelta >= 0 ? "+" : ""}{item.costDelta}</span><span>权限变化：{Object.keys(item.permissionDelta).length ? "是" : "否"}</span>{item.evaluation ? <><span>成功率 {Math.round(item.evaluation.metrics.success_rate * 100)}%</span><span>关键失败率 {Math.round(item.evaluation.metrics.critical_failure_rate * 100)}%</span></> : <span>评测数据尚未生成</span>}</div>
          {item.approvalRequired && item.decision === "PENDING_APPROVAL" && item.skillVersion.status === "PENDING_APPROVAL" ? (
            <footer>
              <button className="approve" disabled={busy} aria-label="批准提案" onClick={() => approve(item)}><Check size={15} />批准进入灰度</button>
              <button disabled={busy} aria-label="拒绝提案" onClick={() => reject(item)}><X size={15} />拒绝</button>
            </footer>
          ) : null}
        </article>
      ))}</div>
    </section>
    <section>
      <div className="learning-heading"><div><h2>技能版本</h2><p>同一时间只有一个激活版本。</p></div><History size={21} /></div>
      <div className="version-list">{data.versions.map((item) => (
        <article key={item.id}>
          <div><strong>v{item.version}</strong><span>{labelFor(STATUS_LABELS.skill, item.status, "状态未知")}</span><small>{labelFor(STATUS_LABELS.risk, item.riskLevel, "风险未知")}</small></div>
          {item.status === "RETIRED" && item.activatedAt ? (
            <button disabled={busy} aria-label={`回滚到 ${item.version}`} onClick={() => rollback(item)}>回滚到此版本</button>
          ) : null}
        </article>
      ))}</div>
    </section>
    <section>
      <div className="learning-heading"><div><h2>审计记录</h2><p>仅追加，不提供修改或删除入口。</p></div><span>{data.audit.length} 条</span></div>
      <div className="audit-list">{data.audit.map((item) => <article key={item.id}>
        <strong>{labelFor(STATUS_LABELS.auditEvent, item.eventType, "其他审计事件")}</strong>
        <span>{labelFor(STATUS_LABELS.auditActor, item.actorType, "未知操作者")} · {item.actorId}</span>
        <time>{new Date(item.createdAt).toLocaleString("zh-CN")}</time>
        <div className="audit-target">
          <span title={item.targetType}>目标 · {labelFor(STATUS_LABELS.auditTarget, item.targetType, "其他对象")}</span>
          <code>{item.targetId}</code>
        </div>
        <details className="audit-payload">
          <summary>查看事件详情</summary>
          <pre>{pretty(item.payload)}</pre>
        </details>
      </article>)}</div>
    </section>
  </main>;
}
