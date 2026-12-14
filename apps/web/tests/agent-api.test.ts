import { describe, expect, it, vi } from "vitest";

import {
  agentMediaUrl,
  createSession,
  loadGeneration,
  previewPromotionLayout,
  sendMessage,
} from "@/lib/agent-api";


const session = {
  id: "session-1",
  title: "新对话",
  createdAt: "2026-11-17T00:00:00Z",
  updatedAt: "2026-11-17T00:00:00Z",
};

const message = {
  id: "message-1",
  sessionId: "session-1",
  role: "USER",
  content: "生成商品图",
  clientRequestId: "request-1",
  skillVersion: null,
  createdAt: "2026-11-17T00:00:00Z",
};

const generation = {
  id: "generation-1",
  sessionId: "session-1",
  toolCallId: "tool-1",
  sourceAssetId: "asset-1",
  rootSourceAssetId: "asset-1",
  parentGenerationId: null,
  requestBrief: {
    requiredChanges: [{
      id: "req-1",
      category: "SCENE_COLOR",
      label: "暖色浴室",
      instruction: "改为暖色浴室场景",
      acceptanceCriteria: "背景为暖色且商品不变",
    }],
    preserveRules: ["保持商品"],
    forbiddenChanges: ["不得添加水印"],
    aspectRatio: "3:4",
  },
  prompt: "暖色浴室",
  status: "QUEUED",
  model: "image-model",
  aspectRatio: "3:4",
  size: "1728x2304",
  outputFormat: "png",
  outputAssetId: null,
  outputAsset: null,
  errorCode: null,
  errorMessage: null,
  providerRequestId: null,
  skillVersion: null,
  createdAt: "2026-11-17T00:00:00Z",
  updatedAt: "2026-11-17T00:00:00Z",
  completedAt: null,
  qualityStatus: "PENDING",
  qualityScore: null,
  attemptCount: 0,
  qualityReview: null,
  qualityReviews: [],
  attempts: [],
};

const passedReview = {
  id: "review-1",
  attemptId: "attempt-1",
  attemptNumber: 1,
  verdict: "PASSED",
  score: 95,
  requirementChecks: [{ requirementId: "req-1", status: "PASS", evidence: "暖色场景已完成" }],
  preservationChecks: [
    { code: "PRODUCT_STRUCTURE", status: "PASS", evidence: "结构一致" },
    { code: "TEXT_LOGO", status: "PASS", evidence: "文字一致" },
    { code: "COLOR_MATERIAL", status: "PASS", evidence: "色材一致" },
    { code: "UNREQUESTED_CHANGE", status: "PASS", evidence: "无额外改动" },
  ],
  defects: [],
  summary: "可发布",
  reviewerRequestId: "request-1",
  createdAt: "now",
};


describe("agent api client", () => {
  it("preserves layer appearance settings when loading a design", async () => {
    const style = {
      fontSize: 32, fontWeight: 650, rotation: 30,
      border: { width: 2, color: "#222222" },
      shadow: { blur: 4, offsetX: -2, offsetY: 3, color: "#333333" },
    };
    const design = {
      id: generation.id, title: "版式", width: 100, height: 100, version: 1, reviewStatus: "DRAFT",
      measurements: { product_percent: 0, footer_percent: 0, product_footer_gap_px: 0 },
      layers: [{ id: "text", type: "text", name: "标题", x: 1, y: 2, width: 70, height: 80,
        opacity: 100, visible: true, locked: false, ...style }],
    };
    const payload = { ...generation, design };
    const result = await loadGeneration(generation.id, async () => Response.json(payload), "http://api.test");
    expect(result.design?.layers[0]).toMatchObject(style);
  });

  it("reads the server delivery decision and closes the gate for older responses", async () => {
    const read = (payload: object) => loadGeneration("generation-1",
      async () => Response.json(payload), "http://api.test");
    await expect(read({ ...generation, qualitySource: "LOCAL", deliverable: false }))
      .resolves.toMatchObject({ qualitySource: "LOCAL", deliverable: false });
    await expect(read(generation)).resolves.toMatchObject({ qualitySource: "LEGACY", deliverable: false });
    await expect(read({ ...generation, qualitySource: "UNKNOWN", deliverable: true }))
      .rejects.toThrow("服务返回了无法识别的数据");
  });

  it("reads the platform flag from promotion layout previews", async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify({
      aspectRatio: "3:4", productPercent: 60, footerPercent: 22,
      title: "好物精选", price: "99元", activity: "限时优惠",
      borderColor: "#b8860b", footerColor: "#b31b1b", accentColor: "#f0d9a0", showPlatform: true,
    }), { status: 200 }));
    await expect(previewPromotionLayout("加象牙白展台", fetcher, "http://api.test"))
      .resolves.toMatchObject({ showPlatform: true, aspectRatio: "3:4" });
  });

  it("creates sessions with only the local API payload", async () => {
    const fetcher = vi.fn(async (_input: string, init?: RequestInit) => {
      expect(init?.method).toBe("POST");
      expect(JSON.parse(String(init?.body))).toEqual({ title: "产品图" });
      expect(String(init?.body)).not.toMatch(/ARK|api.?key|model/i);
      return new Response(JSON.stringify(session), { status: 201 });
    });

    await expect(createSession("产品图", fetcher, "http://api.test")).resolves.toEqual(session);
    expect(fetcher).toHaveBeenCalledWith(
      "http://api.test/api/v1/agent/sessions",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("sends multipart content, opaque request id and optional file without credentials", async () => {
    const ids = ["11111111-1111-4111-8111-111111111111"];
    const uuid = vi.spyOn(globalThis.crypto, "randomUUID").mockImplementation(() => ids.shift()!);
    const file = new File([new Uint8Array([1, 2, 3])], "product.png", { type: "image/png" });
    const responsePayload = {
      userMessage: message,
      assistantMessage: { ...message, id: "assistant-1", role: "ASSISTANT", content: "开始生成" },
      toolCalls: [],
      generation,
    };
    const fetcher = vi.fn(async (_input: string, init?: RequestInit) => {
      const form = init?.body as FormData;
      expect(form.get("content")).toBe("生成商品图");
      expect(form.get("clientRequestId")).toBe("11111111-1111-4111-8111-111111111111");
      expect(form.get("file")).toBe(file);
      expect([...form.keys()]).toEqual(["content", "clientRequestId", "file"]);
      return new Response(JSON.stringify(responsePayload), { status: 200 });
    });

    const result = await sendMessage(
      "session-1",
      "生成商品图",
      file,
      fetcher,
      "http://api.test",
    );

    expect(result.generation?.status).toBe("QUEUED");
    expect(fetcher).toHaveBeenCalledTimes(1);
    uuid.mockRestore();
  });

  it("validates polling responses instead of trusting unknown JSON", async () => {
    const good = async () => new Response(JSON.stringify({ ...generation, status: "RUNNING" }));
    await expect(loadGeneration("generation-1", good, "http://api.test")).resolves.toMatchObject({
      status: "RUNNING",
    });
    const bad = async () => new Response(JSON.stringify({ ...generation, status: "DONE" }));
    await expect(loadGeneration("generation-1", bad, "http://api.test")).rejects.toThrow(
      "服务返回了无法识别的数据",
    );
  });

  it("parses every quality state and rejects malformed quality reports", async () => {
    const statuses = ["UNREVIEWED", "PENDING", "REVIEWING", "REPAIRING", "ERROR"];
    for (const qualityStatus of statuses) {
      const fetcher = async () => new Response(JSON.stringify({ ...generation, qualityStatus }));
      await expect(loadGeneration("generation-1", fetcher, "http://api.test")).resolves.toMatchObject({
        qualityStatus,
      });
    }
    const failedReview = {
      ...passedReview,
      verdict: "FAILED",
      score: 60,
      requirementChecks: [{ requirementId: "req-1", status: "FAIL", evidence: "要求未完成" }],
      summary: "要求未完成",
    };
    for (const [qualityStatus, review, score] of [
      ["PASSED", passedReview, 95],
      ["FAILED", failedReview, 60],
    ] as const) {
      const fetcher = async () => new Response(JSON.stringify({
        ...generation,
        status: qualityStatus === "PASSED" ? "COMPLETED" : "FAILED",
        qualityStatus,
        qualityScore: score,
        attemptCount: 1,
        qualityReview: review,
        qualityReviews: [review],
      }));
      await expect(loadGeneration("generation-1", fetcher, "http://api.test")).resolves.toMatchObject({
        qualityStatus,
      });
    }
    const malformed = async () => new Response(JSON.stringify({
      ...generation,
      qualityStatus: "FAILED",
      qualityReview: {
        id: "review-1", verdict: "FAILED", score: 60, summary: "手部错误",
        reviewerRequestId: "request-1", createdAt: "now",
        defects: [{
          code: "HAND_ANATOMY", severity: "UNKNOWN", region: "手部",
          evidence: "粘连", repairInstruction: "修复",
        }],
      },
    }));
    await expect(loadGeneration("generation-1", malformed, "http://api.test")).rejects.toThrow(
      "服务返回了无法识别的数据",
    );
  });

  it("parses complete itemized evidence and fails closed on inconsistent checks", async () => {
    const passed = {
      ...generation,
      status: "COMPLETED",
      qualityStatus: "PASSED",
      qualityScore: 95,
      attemptCount: 1,
      qualityReview: passedReview,
      qualityReviews: [passedReview],
    };
    const fetcher = async () => new Response(JSON.stringify(passed));
    await expect(loadGeneration("generation-1", fetcher, "http://api.test")).resolves.toMatchObject({
      rootSourceAssetId: "asset-1",
      requestBrief: { requiredChanges: [{ id: "req-1" }] },
      qualityReviews: [{ attemptNumber: 1, requirementChecks: [{ status: "PASS" }] }],
    });

    const unknownId = {
      ...passed,
      qualityReview: {
        ...passedReview,
        requirementChecks: [{ requirementId: "unknown", status: "PASS", evidence: "x" }],
      },
      qualityReviews: [{
        ...passedReview,
        requirementChecks: [{ requirementId: "unknown", status: "PASS", evidence: "x" }],
      }],
    };
    const missingPreservation = {
      ...passed,
      qualityReview: { ...passedReview, preservationChecks: passedReview.preservationChecks.slice(0, 3) },
      qualityReviews: [{ ...passedReview, preservationChecks: passedReview.preservationChecks.slice(0, 3) }],
    };
    const noEvidence = {
      ...generation,
      status: "COMPLETED",
      qualityStatus: "PASSED",
      qualityScore: 95,
      qualityReview: null,
      qualityReviews: [],
    };
    for (const payload of [unknownId, missingPreservation, noEvidence]) {
      const malformedFetcher = async () => new Response(JSON.stringify(payload));
      await expect(loadGeneration("generation-1", malformedFetcher, "http://api.test")).rejects.toThrow(
        "服务返回了无法识别的数据",
      );
    }
  });

  it("treats legacy generation payloads as unreviewed", async () => {
    const { qualityStatus: _qualityStatus, qualityScore: _qualityScore,
      attemptCount: _attemptCount, qualityReview: _qualityReview,
      qualityReviews: _qualityReviews, attempts: _attempts,
      rootSourceAssetId: _rootSourceAssetId, requestBrief: _requestBrief,
      ...legacy } = generation;
    const fetcher = async () => new Response(JSON.stringify(legacy));

    await expect(loadGeneration("generation-1", fetcher, "http://api.test")).resolves.toMatchObject({
      qualityStatus: "UNREVIEWED", qualityScore: null, attemptCount: 0, attempts: [],
    });
  });

  it("loads historical passes whose root image can no longer be verified", async () => {
    const payload = {
      ...generation, status: "COMPLETED", rootSourceAssetId: null,
      qualitySource: "LEGACY", deliverable: false, qualityStatus: "PASSED",
      qualityScore: 95, qualityReview: passedReview, qualityReviews: [passedReview],
    };
    await expect(loadGeneration("generation-1", async () => Response.json(payload), "http://api.test"))
      .resolves.toMatchObject({ qualitySource: "LEGACY", rootSourceAssetId: null, deliverable: false });
  });

  it("converts API details to readable Chinese errors", async () => {
    const fetcher = async () => new Response(JSON.stringify({ detail: "图片不能超过 30MB。" }), { status: 400 });
    await expect(createSession("x", fetcher, "http://api.test")).rejects.toThrow(
      "图片不能超过 30MB。",
    );
  });

  it("builds registered media URLs without accepting a path", () => {
    expect(agentMediaUrl("abc123.png", "http://api.test")).toBe(
      "http://api.test/media/abc123.png",
    );
    expect(() => agentMediaUrl("../secret.png", "http://api.test")).toThrow("媒体标识无效");
  });
});
