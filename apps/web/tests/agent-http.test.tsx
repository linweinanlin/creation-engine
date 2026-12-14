import { createServer } from "node:http";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { GenerationCard } from "@/components/agent/GenerationCard";
import { agentMediaUrl, loadGeneration } from "@/lib/agent-api";

const now = "2026-11-30T12:00:00Z";
const opaqueName = "aa112233445566778899aabbccddeeff.png";
const asset = { id: "result", sessionId: "session", kind: "GENERATION",
  mediaType: "image/png", originalName: "result.png", opaqueName, sizeBytes: 42, createdAt: now };
const generation = {
  sessionId: "session", toolCallId: "tool", sourceAssetId: "source", rootSourceAssetId: "source",
  outputAssetId: asset.id, outputAsset: asset, prompt: "商品场景图",
  status: "COMPLETED", model: "fake-image", aspectRatio: "1:1", size: "1024x1024", outputFormat: "png",
  completedAt: now, updatedAt: now, createdAt: now,
  requestBrief: {
    requiredChanges: [{ id: "scene", category: "SCENE_COLOR", label: "暖色背景",
      instruction: "改为暖色背景", acceptanceCriteria: "背景为暖色且商品保持不变" }],
    preserveRules: ["保持商品"], forbiddenChanges: ["不可增加水印"], aspectRatio: "1:1",
  },
  qualityStatus: "PASSED", qualityScore: 95, attemptCount: 1,
};
const review = {
  id: "review", attemptId: "first-attempt", attemptNumber: 1,
  verdict: "PASSED", score: 95, defects: [], summary: "已通过", reviewerRequestId: "review-request",
  requirementChecks: [{ requirementId: "scene", status: "PASS", evidence: "背景为暖色" }],
  preservationChecks: ["PRODUCT_STRUCTURE", "TEXT_LOGO", "COLOR_MATERIAL", "UNREQUESTED_CHANGE"]
    .map((code) => ({ code, status: "PASS", evidence: "保持不变" })),
  createdAt: now,
};
const responses = {
  "model-pass": { ...generation, id: "model-pass", qualitySource: "MODEL", deliverable: true,
    qualityReview: review, qualityReviews: [review] },
  "legacy-pass": { ...generation, id: "legacy-pass", qualitySource: "LEGACY", deliverable: false,
    qualityReview: review, qualityReviews: [review] },
  "local-adopted": { ...generation, id: "local-adopted", model: "local-white-background",
    qualitySource: "LOCAL", qualityStatus: "UNREVIEWED", qualityScore: null, humanAdoptedAt: now, deliverable: true },
};

describe("generation delivery over HTTP", () => {
  it("uses the server delivery decision after parsing and rendering a generation result", async () => {
    const server = createServer((request, response) => {
      const match = /^\/api\/v1\/generations\/([a-z-]+)$/.exec(request.url ?? "");
      const id = match?.[1];
      if (!id || !Object.hasOwn(responses, id) || request.method !== "GET") {
        response.writeHead(404).end();
        return;
      }
      response.writeHead(200, { "content-type": "application/json" })
        .end(JSON.stringify(responses[id as keyof typeof responses]));
    });
    await new Promise<void>((resolve, reject) => {
      server.once("error", reject);
      server.listen(0, "127.0.0.1", resolve);
    });
    try {
      const address = server.address();
      if (!address || typeof address === "string") throw new Error("HTTP fixture needs a TCP port");
      const origin = `http://127.0.0.1:${address.port}`;
      const jobs = await Promise.all(Object.keys(responses).map((id) => loadGeneration(id, fetch, origin)));
      render(<>{jobs.map((job) => <GenerationCard key={job.id} generation={job}
        mediaUrl={(name) => agentMediaUrl(name, origin)} onContinue={() => {}} onRetry={() => {}} />)}</>);

      const passed = within(screen.getByRole("article", { name: "生图任务 可用" }));
      const historical = within(screen.getByRole("article", { name: "生图任务 历史结果 · 未执行新版自动质检" }));
      const manual = within(screen.getByRole("article", { name: "本地白底任务 已人工确认" }));
      expect(passed.getByRole("link", { name: "下载" })).toHaveAttribute("href", `${origin}/media/${opaqueName}?download=1`);
      expect(passed.getByRole("link", { name: "进入编辑器" })).toHaveAttribute("href", "/editor/model-pass");
      expect(historical.queryByRole("link", { name: "下载" })).toBeNull();
      expect(historical.queryByRole("link", { name: "进入编辑器" })).toBeNull();
      expect(manual.getByRole("link", { name: "下载" })).toBeInTheDocument();
      expect(manual.getByRole("link", { name: "进入编辑器" })).toHaveAttribute("href", "/editor/local-adopted");
    } finally {
      server.close();
      server.closeAllConnections();
    }
  });
});
