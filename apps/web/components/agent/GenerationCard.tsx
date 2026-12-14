import { Download, ImageIcon, Pencil, RefreshCw, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { STATUS_LABELS, type AgentGeneration } from "@creation-engine/contracts";

import { QualityEvidence } from "./QualityEvidence";

const statusLabel = (generation: AgentGeneration) => {
  const { qualityStatus, status } = generation;
  if (qualityStatus === "REVIEWING" || qualityStatus === "REPAIRING") return STATUS_LABELS.quality[qualityStatus];
  if (generation.deliverable && generation.humanAdoptedAt) return STATUS_LABELS.delivery.ADOPTED;
  if (generation.outputAsset && generation.qualitySource === "LEGACY") return STATUS_LABELS.delivery.LEGACY;
  if (generation.outputAsset && generation.qualitySource === "LOCAL") return STATUS_LABELS.delivery.LOCAL;
  if (generation.deliverable) return STATUS_LABELS.delivery.AVAILABLE;
  if (qualityStatus === "FAILED") return STATUS_LABELS.quality.FAILED;
  if (qualityStatus === "ERROR") {
    if (generation.errorCode === "QUALITY_REVIEW_ERROR") return STATUS_LABELS.quality.ERROR;
    return generation.outputAsset ? STATUS_LABELS.delivery.INTERRUPTED : STATUS_LABELS.generation.FAILED;
  }
  return status === "COMPLETED" ? STATUS_LABELS.quality.PENDING : STATUS_LABELS.generation[status];
};

export function GenerationCard({ generation, mediaUrl, onContinue, onRetry, onRetryQuality, onAdopt, busy }: {
  generation: AgentGeneration; mediaUrl: (name: string) => string;
  onContinue: (item: AgentGeneration) => void; onRetry: () => void;
  onRetryQuality?: (item: AgentGeneration) => void; busy?: boolean;
  onAdopt?: (item: AgentGeneration, adopted: boolean) => void;
}) {
  const localWhite = generation.model === "local-white-background";
  const imageUrl = generation.outputAsset ? mediaUrl(generation.outputAsset.opaqueName) : null;
  const modelPassed = generation.qualitySource === "MODEL" && generation.qualityStatus === "PASSED";
  const passed = generation.deliverable && modelPassed;
  const adopted = generation.deliverable && Boolean(generation.humanAdoptedAt);
  const blockedCandidate = Boolean(imageUrl) && !passed && ["FAILED", "COMPLETED"].includes(generation.status);
  const label = statusLabel(generation);
  const active = generation.status === "QUEUED" || generation.status === "RUNNING";
  const candidateAlt = generation.qualityStatus === "FAILED" ? "未通过质检的候选商品图" : "尚未获得发布许可的候选商品图";
  const measurements = generation.design?.measurements;
  const blockedExplanation = generation.qualitySource === "LOCAL"
    ? "白底合成已完成。请核对原始抠图边缘后确认采用。"
    : generation.qualitySource === "LEGACY"
      ? "该历史结果未执行新版自动质检，无法证明它已通过或未通过。"
      : generation.errorMessage ?? "自动质检未返回可验证结果。";
  return <article className={`generation-card status-${generation.qualityStatus.toLowerCase()}`} aria-label={`${localWhite ? "本地白底任务" : "生图任务"} ${label}`}>
    <header><ImageIcon size={17} /><strong>{localWhite ? "本地白底主图" : "商品图生成任务"}</strong>{!localWhite && generation.attemptCount > 0 ? <b className="attempt-count">尝试 {generation.attemptCount}/2</b> : null}<span>{label}</span></header>
    {passed && imageUrl ? <div className="generation-result"><img src={imageUrl} alt="智能体生成的可用商品图" /><div className="generation-actions"><a href={`${imageUrl}?download=1`} download><Download size={16} />下载</a><button type="button" onClick={() => onContinue(generation)}><Pencil size={16} />继续修改</button><Link href={`/editor/${generation.id}`}>进入编辑器</Link><p>自动质检已通过。发布前请核对平台规范。</p></div></div> : null}
    {blockedCandidate && imageUrl ? <div className={`generation-result${localWhite ? " local-white-result" : ""}${generation.deliverable ? "" : " blocked"}`}><img src={imageUrl} alt={localWhite ? "本地合成的白底商品主图" : candidateAlt} /><div className="generation-actions">
      {adopted ? <strong>已人工确认采用</strong> : <strong className="not-publishable"><ShieldAlert size={16} />待人工确认</strong>}
      <p>{blockedExplanation}</p>
      {generation.deliverable || generation.qualitySource === "MODEL" ? <a href={`${imageUrl}?download=1${generation.deliverable ? "" : "&draft=1"}`} download>
        <Download size={16} />{generation.deliverable ? "下载" : "下载草稿"}
      </a> : null}
      {generation.deliverable ? <Link href={`/editor/${generation.id}`}>进入编辑器</Link> : null}
      {onAdopt ? <button type="button" disabled={busy} onClick={() => onAdopt(generation, !adopted)}>
        {adopted ? "撤销采用" : "确认采用"}
      </button> : null}
      <button type="button" disabled={busy} onClick={() => onContinue(generation)}><Pencil size={16} />继续人工修改</button>
      {generation.errorCode === "QUALITY_REVIEW_ERROR" && onRetryQuality ? <button type="button" disabled={busy}
        onClick={() => onRetryQuality(generation)}><RefreshCw size={15} />重试质检</button> : null}
    </div></div> : null}
    {measurements ? <p className="generation-measurements">实际布局 · 商品高度 {measurements.product_percent}% · 底部促销区 {measurements.footer_percent}% · 间距 {measurements.product_footer_gap_px} px</p> : null}
    {generation.qualitySource === "MODEL" && (generation.qualityStatus === "PASSED" || generation.qualityStatus === "FAILED") ? <QualityEvidence generation={generation} /> : null}
    {active ? <p className="generation-progress">{localWhite ? "正在处理本地白底合成…" : generation.qualityStatus === "REVIEWING" ? "正在检查商品结构、手部、文字、颜色与生成瑕疵…" : generation.qualityStatus === "REPAIRING" ? "首图未通过，正在执行唯一一次自动修复…" : generation.status === "QUEUED" ? "任务已进入本地单并发队列…" : "Seedream 正在生成候选图…"}</p> : null}
    {generation.status === "FAILED" && !imageUrl ? <div className="generation-error"><p>{generation.errorMessage ?? "生成失败，请让智能体分析后重试。"}</p>{!localWhite ? <button type="button" onClick={onRetry}><RefreshCw size={15} />让智能体重试</button> : null}</div> : null}
  </article>;
}
