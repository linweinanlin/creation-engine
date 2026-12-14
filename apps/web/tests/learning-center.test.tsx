import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { LearningCenter, type LearningCenterApi } from "@/components/learning/LearningCenter";
import { completeCanary, type LearningProposal, type LearningSnapshot, type SkillVersion } from "@/lib/learning-api";


const memory = { id: "m1", scope: "global", key: "ratio", value: "3:4", sourceType: "EXPLICIT" as const, sourceMessageId: "source-1", confidence: 1, enabled: true, createdAt: "2026-01-01", updatedAt: "2026-01-01" };
const qualityMemory = { id: "quality:q1", scope: "quality", key: "HAND_ANATOMY", value: { defectCode: "HAND_ANATOMY", occurrenceCount: 3, guidance: "若画面出现手部，必须五指数量正确、清晰分离。", lastEvidence: "两根手指粘连", lastGenerationId: "g1" }, sourceType: "OBSERVED" as const, sourceMessageId: null, confidence: 1, enabled: true, createdAt: "2026-01-01", updatedAt: "2026-01-02" };
const requirementMemory = { id: "requirement:r1", scope: "requirement", key: "TEXTURE_DETAIL", value: { category: "TEXTURE_DETAIL", occurrenceCount: 4, guidance: "纹理细节类要求必须逐项对照验收标准。", lastEvidence: "FAIL：TEXTURE_DETAIL 类要求未通过自动逐项验收", lastGenerationId: "g2" }, sourceType: "OBSERVED" as const, sourceMessageId: null, confidence: 1, enabled: true, createdAt: "2026-01-01", updatedAt: "2026-01-02" };
const version: SkillVersion = { id: "v2", skillName: "product-image-agent", version: "1.0.1", status: "PENDING_APPROVAL", config: { prompt_overlays: ["避免人物"] }, parentVersionId: "v1", riskLevel: "HIGH", createdAt: "2026-01-01", activatedAt: null };
const proposal: LearningProposal = { id: "p1", skillVersionId: "v2", summary: "强化商品主体", changes: { model: "new-model" }, evidence: ["用户明确反馈"], costDelta: 0.2, permissionDelta: { external: true }, approvalRequired: true, decision: "PENDING_APPROVAL", createdAt: "2026-01-01", decidedAt: null, skillVersion: version, baselineConfig: { prompt_overlays: [] }, evaluation: { metrics: { success_rate: 1, critical_failure_rate: 0, cost_estimate: 1 }, passed: true } };
const baseline: SkillVersion = { ...version, id: "v1", version: "1.0.0", status: "ACTIVE", activatedAt: "2026-01-01" };
const snapshot: LearningSnapshot = { memories: [memory, qualityMemory, requirementMemory], proposals: [proposal], versions: [baseline, version], audit: [{ id: "a1", eventType: "SKILL_PROPOSED", actorType: "AGENT", actorId: "learning-service", targetType: "PROPOSAL", targetId: "proposal-audit-1", payload: { skill_version: "1.0.1", decision: "PENDING_APPROVAL" }, createdAt: "2026-01-01" }] };

function api(): LearningCenterApi {
  return {
    loadLearning: vi.fn(async () => snapshot),
    updateMemory: vi.fn(async () => ({ ...memory, enabled: false })),
    deleteMemory: vi.fn(async () => undefined),
    approveProposal: vi.fn(async (): Promise<SkillVersion> => ({ ...version, status: "CANARY" })),
    rejectProposal: vi.fn(async (): Promise<LearningProposal> => ({ ...proposal, decision: "REJECTED_BY_USER" })),
    rollbackSkill: vi.fn(async () => baseline),
  };
}

describe("LearningCenter", () => {
  it("shows the audit target and lets the user inspect its recorded payload", async () => {
    render(<LearningCenter api={api()} />);
    expect(await screen.findByText("proposal-audit-1")).toBeInTheDocument();
    expect(screen.getByText("目标 · 改进提案")).toHaveAttribute("title", "PROPOSAL");
    await userEvent.click(screen.getByText("查看事件详情"));
    expect(screen.getByText(/"decision": "PENDING_APPROVAL"/)).toBeVisible();
  });

  it("shows memory controls, exact diffs, evidence, risk, cost, metrics and audit", async () => {
    render(<LearningCenter api={api()} />);
    expect(await screen.findByText("长期记忆")).toBeInTheDocument();
    expect(screen.getByText("3:4")).toBeInTheDocument();
    expect(screen.getByText(/用户明确反馈/)).toBeInTheDocument();
    expect(screen.getByText(/new-model/)).toBeInTheDocument();
    expect(screen.getByText(/费用变化：\+0.2/)).toBeInTheDocument();
    expect(screen.getByText(/权限变化：是/)).toBeInTheDocument();
    expect(screen.getByText(/成功率 100%/)).toBeInTheDocument();
    expect(screen.getAllByText("待审批")).toHaveLength(2);
    expect(screen.getAllByText("高风险").length).toBeGreaterThan(0);
    expect(screen.getByText(/当前仅确定性质量学习可用/)).toBeInTheDocument();
    expect(screen.getByText("提交改进提案")).toBeInTheDocument();
    expect(screen.getByText(/智能体 · learning-service/)).toBeInTheDocument();
    expect(screen.getByText("手部结构")).toBeInTheDocument();
    expect(screen.getByText("出现 3 次")).toBeInTheDocument();
    expect(screen.getByText(/五指数量正确/)).toBeInTheDocument();
    expect(screen.getByText(/两根手指粘连/)).toBeInTheDocument();
    expect(screen.getByText("纹理细节")).toBeInTheDocument();
    expect(screen.getByText("出现 4 次")).toBeInTheDocument();
    expect(screen.getByText(/纹理细节类要求必须逐项/)).toBeInTheDocument();
    expect(screen.queryByText(/FAIL：TEXTURE_DETAIL/)).not.toBeInTheDocument();
  });

  it("labels human audit actors and does not invent evaluation metrics", async () => {
    const client = api();
    vi.mocked(client.loadLearning).mockResolvedValue({
      ...snapshot,
      proposals: [{ ...proposal, evaluation: null }],
      audit: [{ ...snapshot.audit[0], eventType: "GENERATION_ADOPTED", actorType: "HUMAN",
        actorId: "local-user", targetType: "GENERATION", targetId: "generation-1" }],
    });
    render(<LearningCenter api={client} />);
    expect(await screen.findByText("评测数据尚未生成")).toBeInTheDocument();
    expect(screen.getByText(/用户 · local-user/)).toBeInTheDocument();
    expect(screen.getByText("人工采用候选图")).toBeInTheDocument();
  });

  it("requires confirmation for memory deletion, approval, rejection, and rollback", async () => {
    const client = api();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.mocked(client.loadLearning).mockResolvedValue({ ...snapshot, versions: [{ ...baseline, status: "RETIRED" }, version] });
    render(<LearningCenter api={client} />);
    await screen.findByText("长期记忆");

    await userEvent.click(screen.getByRole("button", { name: "停用 图片比例" }));
    expect(client.updateMemory).toHaveBeenCalledWith("m1", { enabled: false });
    await userEvent.click(screen.getByRole("button", { name: "删除 图片比例" }));
    expect(client.deleteMemory).toHaveBeenCalledWith("m1");
    await userEvent.click(screen.getByRole("button", { name: "批准提案" }));
    expect(client.approveProposal).toHaveBeenCalledWith("p1");
    await userEvent.click(screen.getByRole("button", { name: "拒绝提案" }));
    expect(client.rejectProposal).toHaveBeenCalledWith("p1", expect.any(String));
    await userEvent.click(screen.getByRole("button", { name: "回滚到 1.0.0" }));
    expect(client.rollbackSkill).toHaveBeenCalledWith("product-image-agent", "1.0.0");
    expect(window.confirm).toHaveBeenCalled();
  });

  it.each([
    { action: "批准提案", decision: "APPROVED_CANARY", status: "CANARY", label: "已批准进入灰度" },
    { action: "拒绝提案", decision: "REJECTED_BY_USER", status: "RETIRED", label: "用户已拒绝" },
  ] as const)("reads fresh proposal and version state after $action", async ({ action, decision, status, label }) => {
    const client = api();
    const skillVersion = { ...version, status };
    vi.mocked(client.loadLearning).mockResolvedValueOnce(snapshot).mockResolvedValueOnce({
      ...snapshot, proposals: [{ ...proposal, decision, skillVersion }], versions: [baseline, skillVersion],
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<LearningCenter api={client} />);

    await userEvent.click(await screen.findByRole("button", { name: action }));
    expect(await screen.findByText(label)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "批准提案" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "拒绝提案" })).not.toBeInTheDocument();
    expect(screen.queryByText("待审批")).not.toBeInTheDocument();
  });

  it("shows the restored active version after rollback", async () => {
    const client = api();
    vi.mocked(client.loadLearning)
      .mockResolvedValueOnce({ ...snapshot, versions: [{ ...baseline, status: "RETIRED" }, { ...version, status: "ACTIVE" }] })
      .mockResolvedValueOnce({ ...snapshot, versions: [baseline, { ...version, status: "RETIRED" }] });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<LearningCenter api={client} />);

    await userEvent.click(await screen.findByRole("button", { name: "回滚到 1.0.0" }));
    expect(await screen.findByText("已回滚到 1.0.0")).toBeInTheDocument();
    expect(screen.getByText("v1.0.0").closest("article")).toHaveTextContent("已激活");
    expect(screen.getByText("v1.0.1").closest("article")).toHaveTextContent("已退役");
  });

  it("submits the canary version and measured metrics to the skill endpoint", async () => {
    const body = { skillVersionId: "v2", metrics: { success_rate: 1, critical_failure_rate: 0, cost_estimate: 1 } };
    const fetcher = vi.fn(async () => Response.json({ ...version, status: "ACTIVE" }));

    await expect(completeCanary("product-image-agent", body, fetcher, "http://test/")).resolves.toMatchObject({ status: "ACTIVE" });
    expect(fetcher).toHaveBeenCalledWith("http://test/api/v1/learning/skills/product-image-agent/canary/complete", expect.objectContaining({
      method: "POST", body: JSON.stringify(body),
    }));
  });
});
