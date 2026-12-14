import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DesignKitWorkspace } from "@/components/designkit/DesignKitWorkspace";
import { designKitApi, type DesignKitSuite } from "@/lib/designkit-api";

describe("DesignKitWorkspace", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("recovers from a transient status error while the automatic refresh window remains open", async () => {
    vi.useFakeTimers();
    const suite: DesignKitSuite = {
      id: "polling-suite", batchId: "batch", status: "PROCESSING", total: 0, createdAt: new Date().toISOString(),
      message: null, options: { description: "轮询", platform: "taobao", market: "CN", language: "Chinese", aspectRatio: "1:1" },
      items: [],
    };
    const refresh = vi.fn()
      .mockRejectedValueOnce(new Error("网络暂不可用"))
      .mockResolvedValue({ ...suite, status: "COMPLETED" });
    render(<DesignKitWorkspace api={{ ...designKitApi, capability: async () => ({ configured: true, tokenSource: "environment" }), list: async () => [suite], refresh }} />);
    await act(async () => {});
    await act(async () => vi.advanceTimersByTimeAsync(3000));
    expect(screen.getByRole("alert")).toHaveTextContent("网络暂不可用");
    await act(async () => vi.advanceTimersByTimeAsync(4000));
    expect(refresh).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("stops automatic status calls at ten minutes while keeping a manual status query available", async () => {
    vi.useFakeTimers();
    const suite: DesignKitSuite = {
      id: "expired-suite", batchId: "batch", status: "PROCESSING", total: 0,
      createdAt: new Date(Date.now() - 10 * 60_000 + 1000).toISOString(),
      message: null, options: { description: "接近轮询时限", platform: "taobao", market: "CN", language: "Chinese", aspectRatio: "1:1" },
      items: [],
    };
    const refresh = vi.fn(async () => ({ ...suite, status: "COMPLETED" as const }));
    render(<DesignKitWorkspace api={{ ...designKitApi, capability: async () => ({ configured: true, tokenSource: "environment" }), list: async () => [suite], refresh }} />);
    await act(async () => {});
    await act(async () => vi.advanceTimersByTimeAsync(3000));
    expect(refresh).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent("自动查询已达到 10 分钟上限");
    fireEvent.click(screen.getByRole("button", { name: "查询原任务" }));
    await act(async () => {});
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(refresh).toHaveBeenCalledWith(suite.id);
  });

  it("reports an unrecognized suite status as a local API error", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({
      id: "future", batchId: "batch", status: "FUTURE", total: 0, createdAt: "2026-01-01",
      options: { description: "商品图", platform: "taobao", market: "CN", language: "Chinese", aspectRatio: "3:4" },
      message: null, items: [],
    })));
    await expect(designKitApi.load("future")).rejects.toThrow("无法识别的套图状态");
  });

  it("explains runtime Token expiry before and after a local Token is entered", async () => {
    const user = userEvent.setup();
    const setToken = vi.fn(async () => ({ configured: true, tokenSource: "runtime" as const }));
    render(<DesignKitWorkspace api={{ ...designKitApi, list: async () => [],
      capability: async () => ({ configured: false, tokenSource: null }), setToken }} />);
    const input = await screen.findByLabelText("美图 API Token");
    expect(screen.getByText(/服务重启后需要重新填写/)).toBeInTheDocument();
    expect(screen.getByText(/DESIGNKIT_OPENCLAW_AK/)).toBeInTheDocument();
    await user.type(input, "fake-token-123");
    await user.click(screen.getByRole("button", { name: "保存" }));
    expect(setToken).toHaveBeenCalledWith("fake-token-123");
    expect(await screen.findByText(/本次运行的 Token，重启后需重新填写/)).toBeInTheDocument();
  });

  it("submits to DesignKit and makes returned results available for draft editing and adoption", async () => {
    vi.stubGlobal("URL", { createObjectURL: vi.fn(() => "blob:original"), revokeObjectURL: vi.fn() });
    const suite: DesignKitSuite = {
      id: "suite", batchId: "batch", status: "COMPLETED", total: 1, createdAt: new Date().toISOString(),
      message: null, options: { description: "红金风格", platform: "taobao", market: "CN", language: "Chinese", aspectRatio: "3:4" },
      items: [{ id: "hero", label: "商品主图", opaqueName: "result.png", adopted: false }],
    };
    const api: typeof designKitApi = {
      ...designKitApi,
      capability: vi.fn(async () => ({ configured: true, tokenSource: "environment" as const })),
      list: vi.fn(async () => []),
      submit: vi.fn(async () => suite),
      adopt: vi.fn(async () => ({ ...suite, items: [{ ...suite.items[0], adopted: true }] })),
    };
    const user = userEvent.setup();
    render(<DesignKitWorkspace api={api} />);
    await screen.findByRole("button", { name: "已设置 Token" });
    const photo = new File(["product"], "product.png", { type: "image/png" });
    await user.upload(screen.getByLabelText("上传商品原图"), photo);
    await user.type(screen.getByLabelText("商品信息和出图要求"), "红金风格");
    await user.selectOptions(screen.getByLabelText("画幅"), "3:4");
    expect(screen.getByText("生成费用由美图账户承担。")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "确认生成" }));
    expect(api.submit).toHaveBeenCalledWith(suite.options, photo, expect.any(String));
    const draft = await screen.findByRole("link", { name: "下载草稿" });
    expect(draft).toHaveAttribute("href", expect.stringContaining("?download=1&draft=1"));
    expect(screen.getByRole("link", { name: "编辑" })).toHaveAttribute("href", "/designkit/suite/hero");
    await user.click(screen.getByRole("button", { name: "确认采用" }));
    expect(api.adopt).toHaveBeenCalledWith("suite", "hero", true);
    expect(await screen.findByRole("link", { name: "下载" })).toHaveAttribute("href", expect.stringMatching(/\?download=1$/));
  });
});
