import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import DesignKitEditor from "@/app/designkit/[jobId]/[itemId]/page";
import { designKitApi } from "@/lib/designkit-api";

afterEach(() => vi.restoreAllMocks());

it("opens the chosen DesignKit item with its siblings in suite order", async () => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  const cover = { id: "cover", label: "首图", opaqueName: "cover.png", adopted: true, width: 800, height: 800 };
  const detail = { id: "detail", label: "详情图", opaqueName: "detail.png", adopted: false, width: 600, height: 800 };
  vi.spyOn(designKitApi, "load").mockResolvedValue({
    id: "suite", batchId: "batch", status: "COMPLETED", total: 2, items: [cover, detail],
    options: { description: "卖点", platform: "taobao", market: "CN", language: "Chinese", aspectRatio: "3:4" },
    message: null, createdAt: "2026-11-30T00:00:00Z",
  });
  vi.spyOn(designKitApi, "loadItem").mockImplementation(async (_suiteId, itemId) => itemId === "cover" ? cover : detail);
  const user = userEvent.setup();

  render(await DesignKitEditor({ params: Promise.resolve({ jobId: "suite", itemId: "detail" }) }));
  expect(screen.getByRole("button", { name: "详情图" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("button", { name: "导出草稿" })).toBeInTheDocument();
  expect(screen.getByLabelText("宽度")).toHaveValue(600);

  await user.click(screen.getByRole("button", { name: "首图" }));
  expect(screen.getByRole("button", { name: "导出" })).toBeInTheDocument();
  expect(screen.getByLabelText("宽度")).toHaveValue(800);
});
