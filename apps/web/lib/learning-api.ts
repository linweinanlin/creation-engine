import type {
  CanaryCompletionRequest, LearningMemorySource, LearningProposalDecision, LearningRiskLevel, SkillVersionStatus,
} from "@creation-engine/contracts";

export interface LearningMemory { id: string; scope: string; key: string; value: unknown; sourceType: LearningMemorySource; sourceMessageId: string | null; confidence: number; enabled: boolean; createdAt: string; updatedAt: string }
export interface SkillVersion { id: string; skillName: string; version: string; status: SkillVersionStatus; config: Record<string, unknown>; parentVersionId: string | null; riskLevel: LearningRiskLevel; createdAt: string; activatedAt: string | null }
export interface LearningProposal { id: string; skillVersionId: string; summary: string; changes: Record<string, unknown>; evidence: unknown[]; costDelta: number; permissionDelta: Record<string, unknown>; approvalRequired: boolean; decision: LearningProposalDecision; createdAt: string; decidedAt: string | null; skillVersion: SkillVersion; baselineConfig: Record<string, unknown>; evaluation: { metrics: Record<string, number>; passed: boolean } | null }
export interface AuditEvent { id: string; eventType: string; actorType: string; actorId: string; targetType: string; targetId: string; payload: Record<string, unknown>; createdAt: string }
export interface LearningSnapshot { memories: LearningMemory[]; proposals: LearningProposal[]; versions: SkillVersion[]; audit: AuditEvent[] }
export type LearningFetcher = (input: string, init?: RequestInit) => Promise<Response>;

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

async function request<T>(path: string, init: RequestInit = {}, fetcher: LearningFetcher = fetch, baseUrl = API_BASE): Promise<T> {
  const response = await fetcher(`${baseUrl.replace(/\/$/, "")}${path}`, init);
  if (response.status === 204) return undefined as T;
  const payload = await response.json().catch(() => null) as T | { detail?: string } | null;
  if (!response.ok) throw new Error(payload && typeof payload === "object" && "detail" in payload && typeof payload.detail === "string" ? payload.detail : `请求失败（${response.status}）`);
  return payload as T;
}

export async function loadLearning(fetcher: LearningFetcher = fetch, baseUrl = API_BASE): Promise<LearningSnapshot> {
  const [memories, proposals, versions, audit] = await Promise.all([
    request<LearningMemory[]>("/api/v1/learning/memories", { cache: "no-store" }, fetcher, baseUrl),
    request<LearningProposal[]>("/api/v1/learning/proposals", { cache: "no-store" }, fetcher, baseUrl),
    request<SkillVersion[]>("/api/v1/learning/skills/product-image-agent/versions", { cache: "no-store" }, fetcher, baseUrl),
    request<AuditEvent[]>("/api/v1/learning/audit", { cache: "no-store" }, fetcher, baseUrl),
  ]);
  return { memories, proposals, versions, audit };
}

export function updateMemory(id: string, change: { value?: unknown; enabled?: boolean }, fetcher: LearningFetcher = fetch, baseUrl = API_BASE) {
  return request<LearningMemory>(`/api/v1/learning/memories/${encodeURIComponent(id)}`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(change) }, fetcher, baseUrl);
}
export function deleteMemory(id: string, fetcher: LearningFetcher = fetch, baseUrl = API_BASE) {
  return request<void>(`/api/v1/learning/memories/${encodeURIComponent(id)}`, { method: "DELETE" }, fetcher, baseUrl);
}
export function approveProposal(id: string, fetcher: LearningFetcher = fetch, baseUrl = API_BASE) {
  return request<SkillVersion>(`/api/v1/learning/proposals/${encodeURIComponent(id)}/approve`, { method: "POST" }, fetcher, baseUrl);
}
export function rejectProposal(id: string, reason: string, fetcher: LearningFetcher = fetch, baseUrl = API_BASE) {
  return request<LearningProposal>(`/api/v1/learning/proposals/${encodeURIComponent(id)}/reject`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ reason }) }, fetcher, baseUrl);
}
export function completeCanary(skillName: string, result: CanaryCompletionRequest, fetcher: LearningFetcher = fetch, baseUrl = API_BASE) {
  return request<SkillVersion>(`/api/v1/learning/skills/${encodeURIComponent(skillName)}/canary/complete`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(result),
  }, fetcher, baseUrl);
}
export function rollbackSkill(skillName: string, targetVersion: string, fetcher: LearningFetcher = fetch, baseUrl = API_BASE) {
  return request<SkillVersion>(`/api/v1/learning/skills/${encodeURIComponent(skillName)}/rollback`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ targetVersion }) }, fetcher, baseUrl);
}
