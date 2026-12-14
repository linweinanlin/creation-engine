import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AgentWorkspace, type AgentWorkspaceApi } from "@/components/agent/AgentWorkspace";
import type { AgentGeneration, AgentSessionDetail } from "@creation-engine/contracts";


const session = { id: "s1", title: "洗护场景", createdAt: "now", updatedAt: "now" };
const requestBrief = {
  requiredChanges: [{
    id: "req-1", category: "SCENE_COLOR" as const, label: "暖色浴室",
    instruction: "改为暖色浴室", acceptanceCriteria: "背景为暖色且商品不变",
  }],
  preserveRules: ["保持商品"], forbiddenChanges: ["不得添加水印"], aspectRatio: "3:4" as const,
};
const passedQualityReview = {
  id: "q1", attemptId: "try1", attemptNumber: 1 as const, verdict: "PASSED" as const,
  score: 95,
  requirementChecks: [{ requirementId: "req-1", status: "PASS" as const, evidence: "暖色场景已完成" }],
  preservationChecks: [
    { code: "PRODUCT_STRUCTURE" as const, status: "PASS" as const, evidence: "结构一致" },
    { code: "TEXT_LOGO" as const, status: "PASS" as const, evidence: "文字一致" },
    { code: "COLOR_MATERIAL" as const, status: "PASS" as const, evidence: "色材一致" },
    { code: "UNREQUESTED_CHANGE" as const, status: "PASS" as const, evidence: "无额外改动" },
  ],
  defects: [], summary: "可以发布", reviewerRequestId: "qr1", createdAt: "now",
};
const baseGeneration: AgentGeneration = {
  id: "g1", sessionId: "s1", toolCallId: "t1", sourceAssetId: "a1",
  rootSourceAssetId: "a1", parentGenerationId: null, requestBrief,
  prompt: "暖色浴室", status: "COMPLETED", model: "image",
  aspectRatio: "3:4", size: "1728x2304", outputFormat: "png", outputAssetId: "out1",
  outputAsset: { id: "out1", sessionId: "s1", kind: "GENERATION", mediaType: "image/png", originalName: null, opaqueName: "result.png", sizeBytes: 10, createdAt: "now" },
  errorCode: null, errorMessage: null, providerRequestId: "p1", skillVersion: null,
  qualitySource: "MODEL", deliverable: true, qualityStatus: "PASSED", qualityScore: 95, attemptCount: 1,
  qualityReview: passedQualityReview,
  qualityReviews: [passedQualityReview],
  attempts: [{ id: "try1", attemptNumber: 1, inputAssetId: "a1", outputAssetId: "out1", prompt: "暖色浴室", providerRequestId: "p1", status: "COMPLETED", createdAt: "now", completedAt: "now" }],
  createdAt: "now", updatedAt: "now", completedAt: "now",
};
const detail: AgentSessionDetail = {
  session,
  messages: [
    { id: "m1", sessionId: "s1", role: "USER", content: "做暖色浴室图", clientRequestId: "r1", skillVersion: null, createdAt: "now" },
    { id: "m2", sessionId: "s1", role: "ASSISTANT", content: "已完成。", clientRequestId: null, skillVersion: null, createdAt: "now" },
  ],
  toolCalls: [],
  generations: [baseGeneration],
};

function api(overrides: Partial<AgentWorkspaceApi> = {}): AgentWorkspaceApi {
  return {
    loadCapability: vi.fn(async () => ({ configured: true, agentConfigured: true, imageConfigured: true, agentModel: "agent", imageModel: "image", maxUploadBytes: 30 * 1024 * 1024, maxPaidToolsPerTurn: 1 })),
    listSessions: vi.fn(async () => [session]),
    createSession: vi.fn(async () => ({ ...session, id: "s2", title: "新对话" })),
    loadSession: vi.fn(async () => detail),
    sendMessage: vi.fn(async () => ({
      userMessage: { ...detail.messages[0], id: "sent-user", content: "新需求" },
      assistantMessage: { ...detail.messages[1], id: "sent-assistant", content: "请补充画面比例。" },
      toolCalls: [], generation: null,
    })),
    sendGenerationAction: vi.fn(async (_sessionId, content, target) => ({
      userMessage: { ...detail.messages[0], id: `target-user-${target.action}`, content },
      assistantMessage: { ...detail.messages[1], id: `target-assistant-${target.action}`, content: "已收到要求。" },
      toolCalls: [], generation: null,
    })),
    sendLocalWhiteBackground: vi.fn(async () => ({
      userMessage: { ...detail.messages[0], id: "white-user", content: "本地做白底" },
      assistantMessage: { ...detail.messages[1], id: "white-assistant", content: "已提交本地白底合成。" },
      toolCalls: [], generation: { ...baseGeneration, id: "white-result", model: "local-white-background",
        qualitySource: "LOCAL" as const, qualityStatus: "UNREVIEWED" as const, deliverable: false, qualityScore: null,
        qualityReview: null, qualityReviews: [] },
    })),
    sendWithStyleReference: vi.fn(async () => ({
      userMessage: { ...detail.messages[0], id: "style-user" },
      assistantMessage: { ...detail.messages[1], id: "style-assistant", content: "已提交按参考图生成的主图。" },
      toolCalls: [], generation: null,
    })),
    loadGeneration: vi.fn(async () => baseGeneration),
    retryGenerationQuality: vi.fn(async () => baseGeneration),
    adoptGeneration: vi.fn(async () => baseGeneration),
    agentMediaUrl: vi.fn((name) => `http://api.test/media/${name}`),
    previewPromotionLayout: vi.fn(async () => ({
      aspectRatio: "3:4" as const, productPercent: 60, footerPercent: 22,
      title: "好物精选", price: "99元", activity: "限时优惠",
      borderColor: "#b8860b", footerColor: "#b31b1b", accentColor: "#f0d9a0", showPlatform: false,
    })),
    ...overrides,
  };
}

describe("AgentWorkspace", () => {
  beforeEach(() => {
    vi.stubGlobal("URL", { createObjectURL: vi.fn(() => "blob:preview"), revokeObjectURL: vi.fn() });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("pauses polling in a hidden tab and waits for the in-flight poll before checking again", async () => {
    vi.useFakeTimers();
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const pending: AgentGeneration = { ...baseGeneration, status: "RUNNING", qualityStatus: "PENDING", deliverable: false };
    let complete: ((generation: AgentGeneration) => void) | undefined;
    const loadGeneration = vi.fn(() => new Promise<AgentGeneration>((resolve) => { complete = resolve; }));
    render(<AgentWorkspace api={api({ loadSession: async () => ({ ...detail, generations: [pending] }), loadGeneration })} />);
    await act(async () => {});
    await act(async () => vi.advanceTimersByTimeAsync(6000));
    expect(loadGeneration).not.toHaveBeenCalled();

    visibility.mockReturnValue("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(loadGeneration).toHaveBeenCalledWith(pending.id);
    await act(async () => vi.advanceTimersByTimeAsync(6000));
    expect(loadGeneration).toHaveBeenCalledTimes(1);

    await act(async () => { complete?.(baseGeneration); });
    expect(screen.getByRole("article", { name: "生图任务 可用" })).toBeInTheDocument();
  });

  it("updates successful generations even when another status endpoint fails", async () => {
    vi.useFakeTimers();
    const pending: AgentGeneration = { ...baseGeneration, status: "RUNNING", qualityStatus: "PENDING", deliverable: false };
    const second = { ...pending, id: "g2", prompt: "另一张图" };
    const loadGeneration = vi.fn(async (id: string) => {
      if (id === "g1") throw new Error("状态请求失败");
      return { ...baseGeneration, id };
    });
    render(<AgentWorkspace api={api({ loadSession: async () => ({ ...detail, generations: [pending, second] }), loadGeneration })} />);
    await act(async () => {});
    await act(async () => vi.advanceTimersByTimeAsync(2000));
    expect(screen.getByRole("article", { name: "生图任务 可用" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("暂时无法更新生图进度");

    fireEvent.click(screen.getByRole("button", { name: "查询任务状态" }));
    await act(async () => {});
    expect(loadGeneration.mock.calls.map(([id]) => id)).toEqual(["g1", "g2", "g1"]);
  });

  it("offers local white background for uploaded PNG even without Ark", async () => {
    const client = api({
      loadCapability: vi.fn(async () => ({ configured: false, agentConfigured: false, imageConfigured: false, agentModel: "agent", imageModel: "image", maxUploadBytes: 30 * 1024 * 1024, maxPaidToolsPerTurn: 1 })),
    });
    render(<AgentWorkspace api={client} />);
    await screen.findByText("做暖色浴室图");
    const file = new File([new Uint8Array([1])], "cutout.png", { type: "image/png" });
    await userEvent.upload(screen.getByLabelText("上传商品图"), file);
    await userEvent.click(screen.getByRole("button", { name: "本地做白底" }));
    expect(client.sendLocalWhiteBackground).toHaveBeenCalledWith("s1", file);
    expect(await screen.findByText("已提交本地白底合成。")).toBeInTheDocument();
    const white = screen.getByRole("article", { name: "本地白底任务 本地合成 · 未经模型质检" });
    expect(white.querySelector("a")).toBeNull();
    expect(white.textContent).toContain("确认采用");
    expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
  });

  it("sends product and visual reference in separate slots with the description", async () => {
    const client = api();
    render(<AgentWorkspace api={client} />);
    await screen.findByText("做暖色浴室图");
    const product = new File(["product"], "product.png", { type: "image/png" });
    const reference = new File(["style"], "style.png", { type: "image/png" });
    await userEvent.upload(screen.getByLabelText("上传风格参考图"), reference);
    await userEvent.type(screen.getByLabelText("图片需求"), "参考红金边框，价格 89 元");
    expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
    await userEvent.upload(screen.getByLabelText("上传商品图"), product);
    await userEvent.click(screen.getByRole("button", { name: "发送" }));
    expect(client.sendWithStyleReference).toHaveBeenCalledWith("s1", "参考红金边框，价格 89 元", product, reference);
    expect(await screen.findByText("已提交按参考图生成的主图。")).toBeInTheDocument();
  });

  it("keeps both preview URLs live under Strict Mode", async () => {
    const live = new Set<string>();
    let next = 0;
    vi.stubGlobal("URL", {
      createObjectURL: vi.fn(() => { const url = `blob:preview-${++next}`; live.add(url); return url; }),
      revokeObjectURL: vi.fn((url: string) => live.delete(url)),
    });
    render(<AgentWorkspace api={api()} />, { reactStrictMode: true });
    await screen.findByText("做暖色浴室图");
    await userEvent.upload(screen.getByLabelText("上传商品图"), new File(["product"], "2.webp", { type: "image/webp" }));
    await userEvent.upload(screen.getByLabelText("上传风格参考图"), new File(["style"], "3.webp", { type: "image/webp" }));
    for (const alt of ["待发送附件预览", "风格参考图预览"]) {
      expect(live.has((await screen.findByAltText(alt)).getAttribute("src") ?? "")).toBe(true);
    }
    await userEvent.click(screen.getByRole("button", { name: "移除风格参考图" }));
    expect(live.size).toBe(1);
  });

  it("places an earlier image above a later request with no result", async () => {
    const client = api({ loadSession: vi.fn(async () => ({
      ...detail,
      messages: [...detail.messages, { ...detail.messages[0], id: "m3", content: "按红金参考图出新图" }],
      toolCalls: [{ id: "t1", sessionId: "s1", messageId: "m1", toolName: "generate_product_image",
                    arguments: {}, result: {}, status: "COMPLETED" as const, createdAt: "now", completedAt: "now" }],
    })) });
    render(<AgentWorkspace api={client} />);
    const latest = await screen.findByText("按红金参考图出新图");
    const oldResult = screen.getByRole("article", { name: "生图任务 可用" });
    expect(oldResult.compareDocumentPosition(latest) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("restores a session, switches sessions and creates a new one", async () => {
    const second = { ...session, id: "s-other", title: "面霜白底" };
    const client = api({ listSessions: vi.fn(async () => [session, second]) });
    render(<AgentWorkspace api={client} />);
    expect(await screen.findByText("做暖色浴室图")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "面霜白底" }));
    expect(client.loadSession).toHaveBeenLastCalledWith("s-other");
    await userEvent.click(screen.getByRole("button", { name: "新建对话" }));
    expect(client.createSession).toHaveBeenCalled();
  });

  it("creates the first conversation when the restored session list is empty", async () => {
    const client = api({ listSessions: vi.fn(async () => []) });

    render(<AgentWorkspace api={client} />);

    expect(await screen.findByText("从一张商品图开始")).toBeInTheDocument();
    expect(client.createSession).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("正在恢复对话…")).not.toBeInTheDocument();
  });

  it("previews and removes a valid attachment and rejects files over 30MB", async () => {
    render(<AgentWorkspace api={api()} />);
    await screen.findByText("做暖色浴室图");
    const input = screen.getByLabelText("上传商品图");
    const valid = new File([new Uint8Array([1])], "product.png", { type: "image/png" });
    await userEvent.upload(input, valid);
    expect(screen.getByAltText("待发送附件预览")).toHaveAttribute("src", "blob:preview");
    await userEvent.click(screen.getByRole("button", { name: "移除附件" }));
    expect(screen.queryByAltText("待发送附件预览")).not.toBeInTheDocument();
    const oversized = new File([new Uint8Array(30 * 1024 * 1024 + 1)], "large.png", { type: "image/png" });
    fireEvent.change(screen.getByLabelText("上传商品图"), { target: { files: [oversized] } });
    expect(await screen.findByText("图片不能超过 30MB")).toBeInTheDocument();
  });

  it("sends through the agent and renders clarification without fake jobs", async () => {
    const client = api();
    render(<AgentWorkspace api={client} />);
    const composer = await screen.findByLabelText("图片需求");
    await userEvent.type(composer, "新需求");
    await userEvent.click(screen.getByRole("button", { name: "发送" }));
    expect(client.sendMessage).toHaveBeenCalledTimes(1);
    expect(await screen.findByText("请补充画面比例。")).toBeInTheDocument();
  });

  it("renders real status cards and result actions", async () => {
    const statuses = ["QUEUED", "RUNNING", "COMPLETED", "FAILED"] as const;
    const all = statuses.map((status, index) => ({ ...baseGeneration, id: `g${index}`, status, deliverable: status === "COMPLETED", qualityStatus: status === "COMPLETED" ? "PASSED" as const : status === "FAILED" ? "ERROR" as const : "PENDING" as const, outputAsset: status === "COMPLETED" ? baseGeneration.outputAsset : null, errorMessage: status === "FAILED" ? "余额不足" : null }));
    render(<AgentWorkspace api={api({ loadSession: vi.fn(async () => ({ ...detail, generations: all })) })} />);
    expect(await screen.findByText("排队中")).toBeInTheDocument();
    expect(screen.getByText("生成中")).toBeInTheDocument();
    expect(screen.getByText("可用")).toBeInTheDocument();
    expect(screen.getByText("生成失败")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "下载" })).toHaveAttribute("href", "http://api.test/media/result.png?download=1");
    expect(screen.getByRole("link", { name: "进入编辑器" })).toHaveAttribute("href", "/editor/g2");
  });

  it("gates delivery on quality pass and keeps failed candidates previewable", async () => {
    const firstReview = {
      id: "q-first", attemptId: "try1", attemptNumber: 1 as const,
      verdict: "FAILED" as const, score: 62,
      requirementChecks: [{ requirementId: "req-1", status: "PARTIAL" as const, evidence: "暖色氛围仅局部完成" }],
      preservationChecks: passedQualityReview.preservationChecks,
      defects: [{ code: "ARTIFACT" as const, severity: "MAJOR" as const, region: "右下角", evidence: "边缘有重影", repairInstruction: "清理重影" }],
      summary: "第一轮：场景仅部分完成", reviewerRequestId: "qr-first", createdAt: "now",
    };
    const failedPreservation = passedQualityReview.preservationChecks.map((item) =>
      item.code === "COLOR_MATERIAL"
        ? { ...item, status: "FAIL" as const, evidence: "商品颜色由紫色偏为灰色" }
        : item,
    );
    const finalReview = {
      id: "q2", attemptId: "try2", attemptNumber: 2 as const,
      verdict: "FAILED" as const, score: 58,
      requirementChecks: [{ requirementId: "req-1", status: "FAIL" as const, evidence: "暖色浴室场景未完成" }],
      preservationChecks: failedPreservation,
      defects: [{ code: "HAND_ANATOMY" as const, severity: "CRITICAL" as const, region: "手部", evidence: "两根手指粘连", repairInstruction: "修复五指" }],
      summary: "手部结构不可发布", reviewerRequestId: "qr2", createdAt: "now",
    };
    const failed = {
      ...baseGeneration,
      id: "quality-failed",
      status: "FAILED" as const,
      deliverable: false,
      qualityStatus: "FAILED" as const,
      qualityScore: 58,
      attemptCount: 2,
      errorCode: "QUALITY_GATE_FAILED",
      errorMessage: "关键缺陷：手部结构。1 项要求未完成。自动修复已用尽，请调整画面中的手部。",
      qualityReview: finalReview,
      qualityReviews: [firstReview, finalReview],
    };
    render(<AgentWorkspace api={api({ loadSession: vi.fn(async () => ({ ...detail, generations: [failed] })) })} />);

    expect(await screen.findByText("质检未通过")).toBeInTheDocument();
    expect(screen.getByAltText("未通过质检的候选商品图")).toBeInTheDocument();
    expect(screen.getByText("待人工确认")).toBeInTheDocument();
    expect(screen.getByText(/关键缺陷.*手部结构.*1 项要求未完成.*自动修复已用尽/)).toBeInTheDocument();
    expect(screen.getByText("暖色浴室场景未完成")).toBeInTheDocument();
    expect(screen.getByText("商品颜色由紫色偏为灰色")).toBeInTheDocument();
    expect(screen.getByText("两根手指粘连")).toBeInTheDocument();
    expect(screen.getByText("修复五指")).toBeInTheDocument();
    expect(screen.getByText(/第 1 次.*质检未通过.*62 分/)).toBeInTheDocument();
    expect(screen.getByText(/第 2 次.*质检未通过.*58 分/)).toBeInTheDocument();
    expect(screen.queryByText(/手部结构不可发布/)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "下载" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "进入编辑器" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "下载草稿" })).toHaveAttribute("href", "http://api.test/media/result.png?download=1&draft=1");
    expect(screen.getByRole("button", { name: "确认采用" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "继续人工修改" })).toBeInTheDocument();
  });

  it("shows itemized pass evidence and keeps all delivery actions", async () => {
    render(<AgentWorkspace api={api()} />);
    expect(await screen.findByText("质检分数 95")).toBeInTheDocument();
    expect(screen.getByText("暖色场景已完成")).toBeInTheDocument();
    expect(screen.getByText("结构一致")).toBeInTheDocument();
    expect(screen.getByText(/第 1 次.*质检通过.*95 分/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "下载" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "继续修改" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "进入编辑器" })).toBeInTheDocument();
  });

  it("labels legacy unreviewed results without inventing a failure", async () => {
    const legacy = {
      ...baseGeneration,
      rootSourceAssetId: null,
      requestBrief: null,
      qualitySource: "LEGACY" as const,
      deliverable: false,
      qualityStatus: "UNREVIEWED" as const,
      qualityScore: null,
      qualityReview: null,
      qualityReviews: [],
    };
    render(<AgentWorkspace api={api({ loadSession: vi.fn(async () => ({ ...detail, generations: [legacy] })) })} />);
    expect(await screen.findByText("历史结果 · 未执行新版自动质检")).toBeInTheDocument();
    expect(screen.getByText(/无法证明它已通过或未通过/)).toBeInTheDocument();
    expect(screen.queryByText("质检未通过")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "下载" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "进入编辑器" })).not.toBeInTheDocument();
  });

  it("withholds download and editor entry for historical records with a stored pass", async () => {
    const legacy = { ...baseGeneration, qualitySource: "LEGACY" as const, deliverable: false };
    render(<AgentWorkspace api={api({ loadSession: vi.fn(async () => ({ ...detail, generations: [legacy] })) })} />);
    expect(await screen.findByText("历史结果 · 未执行新版自动质检")).toBeInTheDocument();
    expect(screen.queryByText("质检分数 95")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "下载" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "进入编辑器" })).not.toBeInTheDocument();
  });

  it("explains quality verification errors and makes the candidate editable as a draft", async () => {
    const errored = {
      ...baseGeneration,
      status: "FAILED" as const,
      deliverable: false,
      qualityStatus: "ERROR" as const,
      qualityScore: null,
      qualityReview: null,
      qualityReviews: [],
      errorCode: "QUALITY_REVIEW_ERROR",
      errorMessage: "自动质检未返回可验证结果",
    };
    const client = api({ loadSession: vi.fn(async () => ({ ...detail, generations: [errored] })) });
    render(<AgentWorkspace api={client} />);
    expect(await screen.findByText("质检未完成")).toBeInTheDocument();
    expect(screen.getByText("自动质检未返回可验证结果")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "下载" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "进入编辑器" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "重试质检" }));
    expect(client.retryGenerationQuality).toHaveBeenCalledWith(errored.id);
    expect(await screen.findByRole("link", { name: "下载" })).toBeInTheDocument();
  });

  it("shows review and repair progress with the two-attempt counter", async () => {
    const reviewing = { ...baseGeneration, id: "reviewing", status: "RUNNING" as const, qualityStatus: "REVIEWING" as const, attemptCount: 1, outputAsset: null, outputAssetId: null };
    const repairing = { ...baseGeneration, id: "repairing", status: "RUNNING" as const, qualityStatus: "REPAIRING" as const, attemptCount: 2, outputAsset: null, outputAssetId: null };
    render(<AgentWorkspace api={api({ loadSession: vi.fn(async () => ({ ...detail, generations: [reviewing, repairing] })) })} />);

    expect(await screen.findByText("自动质检中")).toBeInTheDocument();
    expect(screen.getByText("自动修复中")).toBeInTheDocument();
    expect(screen.getByText("尝试 1/2")).toBeInTheDocument();
    expect(screen.getByText("尝试 2/2")).toBeInTheDocument();
  });

  it("prefills continued edits and retries failed work as user messages", async () => {
    const failed = { ...baseGeneration, id: "failed", status: "FAILED" as const, deliverable: false, qualityStatus: "ERROR" as const, outputAsset: null, errorMessage: "失败" };
    const client = api({ loadSession: vi.fn(async () => ({ ...detail, generations: [baseGeneration, failed] })) });
    render(<AgentWorkspace api={client} />);
    await screen.findByText("可用");
    await userEvent.click(screen.getByRole("button", { name: "继续修改" }));
    const composer = screen.getByLabelText("图片需求");
    expect(composer).toHaveValue("继续修改这张图：");
    await userEvent.type(composer, "改为冷色");
    await userEvent.click(screen.getByRole("button", { name: "发送" }));
    expect(client.sendGenerationAction).toHaveBeenCalledWith("s1", "继续修改这张图：改为冷色", { action: "edit", generationId: "g1" });
    expect(await screen.findByText("继续修改这张图：改为冷色")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "让智能体重试" }));
    expect(client.sendGenerationAction).toHaveBeenCalledWith("s1", "请重试这次失败的任务", { action: "retry", generationId: "failed" });
    expect(await screen.findByText("请重试这次失败的任务")).toBeInTheDocument();
  });

  it("scrolls to a result when it finishes without adding a chat message", async () => {
    let scrollPosition = 0;
    const height = vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(500);
    const scrolled = vi.spyOn(Element.prototype, "scrollTop", "set").mockImplementation((value) => {
      scrollPosition = value;
    });
    try {
      const running = { ...baseGeneration, status: "RUNNING" as const, qualityStatus: "REVIEWING" as const,
        deliverable: false, outputAsset: null, outputAssetId: null };
      const client = api({ loadSession: vi.fn(async () => ({ ...detail, generations: [running] })) });
      render(<AgentWorkspace api={client} />);
      expect(await screen.findByText("自动质检中")).toBeInTheDocument();
      scrollPosition = 0;
      expect(await screen.findByRole("link", { name: "进入编辑器" }, { timeout: 4000 })).toBeInTheDocument();
      expect(scrollPosition).toBe(500);
    } finally {
      height.mockRestore();
      scrolled.mockRestore();
    }
  }, 6500);

  it("discloses the maximum two-image cost boundary", async () => {
    render(<AgentWorkspace api={api()} />);
    expect(await screen.findByText("每次任务最多 2 张；首图通过即停止")).toBeInTheDocument();
  });

  it("disables sending when Ark is not configured", async () => {
    const client = api({ loadCapability: vi.fn(async () => ({ configured: false, agentConfigured: false, imageConfigured: false, agentModel: "agent", imageModel: "image", maxUploadBytes: 30 * 1024 * 1024, maxPaidToolsPerTurn: 1 })) });
    render(<AgentWorkspace api={client} />);
    expect(await screen.findByText("尚未配置火山方舟")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
  });
});
