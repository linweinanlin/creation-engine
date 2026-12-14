import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EditorWorkspace } from "@/components/editor/EditorWorkspace";
import { EditorLoadError } from "@/components/editor/EditorLoadError";
import { designDocument, generationDesignDocument } from "@/lib/editor-data";

function mockCanvas() {
  const context = {
    beginPath: vi.fn(), clearRect: vi.fn(), clip: vi.fn(), drawImage: vi.fn(), ellipse: vi.fn(),
    fill: vi.fn(), fillRect: vi.fn(), fillText: vi.fn(), measureText: vi.fn((text: string) => ({ width: text.length * 10 })),
    rect: vi.fn(), restore: vi.fn(), rotate: vi.fn(), save: vi.fn(), setTransform: vi.fn(), stroke: vi.fn(),
    strokeRect: vi.fn(), translate: vi.fn(), shadowColor: "", shadowBlur: 0, shadowOffsetX: 0, shadowOffsetY: 0,
  };
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(context as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockReturnValue("data:image/png;base64,design");
  return context;
}


describe("EditorWorkspace", () => {
  beforeEach(() => {
    mockCanvas();
    Object.defineProperty(window.Image.prototype, "decode", { configurable: true, value: () => Promise.resolve() });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("selects a layer and edits its position", async () => {
    const user = userEvent.setup();
    render(<EditorWorkspace initialDocument={designDocument} />);

    await user.click(screen.getByRole("button", { name: "副标题图层" }));
    const xInput = screen.getByLabelText("X坐标");
    await user.clear(xInput);
    await user.type(xInput, "96");

    expect(screen.getByTestId("selected-layer-name")).toHaveTextContent("副标题");
    expect(xInput).toHaveValue(96);
  });

  it("toggles layer visibility and lock state", async () => {
    const user = userEvent.setup();
    render(<EditorWorkspace initialDocument={designDocument} />);

    await user.click(screen.getByRole("button", { name: "隐藏主标题" }));
    await user.click(screen.getByRole("button", { name: "锁定主标题" }));

    expect(screen.getByRole("button", { name: "显示主标题" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "解锁主标题" })).toBeInTheDocument();
  });

  it("reorders and removes layers and supports undo", async () => {
    const user = userEvent.setup();
    render(<EditorWorkspace initialDocument={designDocument} />);

    const layerList = screen.getByRole("group", { name: "图层列表" });
    await user.click(screen.getByRole("button", { name: "副标题图层" }));
    await user.click(screen.getByRole("button", { name: "上移图层" }));
    expect(within(layerList).getAllByRole("button", { name: /图层$/ })[0]).toHaveAccessibleName("副标题图层");
    await user.click(screen.getByRole("button", { name: "下移图层" }));
    expect(within(layerList).getAllByRole("button", { name: /图层$/ })[0]).toHaveAccessibleName("主标题图层");
    await user.click(screen.getByRole("button", { name: "删除图层" }));
    expect(screen.queryByRole("button", { name: "副标题图层" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "撤销" }));
    expect(screen.getByRole("button", { name: "副标题图层" })).toBeInTheDocument();
  });

  it("edits and saves font size and rotation", async () => {
    const user = userEvent.setup();
    render(<EditorWorkspace initialDocument={designDocument} />);

    const font = screen.getByLabelText("字号");
    const rotation = screen.getByLabelText("旋转角度");
    await user.clear(font);
    await user.type(font, "42");
    await user.clear(rotation);
    await user.type(rotation, "35");
    expect(font).toHaveValue(42);
    expect(rotation).toHaveValue(35);
    await user.click(screen.getByRole("button", { name: "保存版本" }));
    const draft = JSON.parse(window.localStorage.getItem("creation-engine:design:design-1") ?? "null");
    expect(draft.layers[0]).toMatchObject({ fontSize: 42, rotation: 35 });
  });

  it("keeps a deliberately empty document when its only layer is removed and saved", async () => {
    const user = userEvent.setup();
    const document = generationDesignDocument("empty", "/media/example.png");
    const first = render(<EditorWorkspace initialDocument={document} />);
    await user.click(screen.getByRole("button", { name: "删除图层" }));
    await user.click(screen.getByRole("button", { name: "保存版本" }));
    first.unmount();

    render(<EditorWorkspace initialDocument={document} />);
    expect(screen.queryByRole("button", { name: "生成结果图层" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "添加文字" })).toBeEnabled();
  });

  it("saves a new version to local storage", async () => {
    const user = userEvent.setup();
    render(<EditorWorkspace initialDocument={designDocument} />);

    await user.click(screen.getByRole("button", { name: "保存版本" }));

    expect(screen.getByText("版本 2 已保存")).toBeInTheDocument();
    expect(window.localStorage.getItem("creation-engine:design:design-1")).toContain('"version":2');
  });

  it("renders and saves the selected generation source URL", async () => {
    const user = userEvent.setup();
    const generated = generationDesignDocument("generation-1", "http://api.test/media/result.png");
    render(<EditorWorkspace initialDocument={generated} />);

    expect(screen.getByAltText("智能体生成的商品图")).toHaveAttribute("src", "http://api.test/media/result.png");
    await user.click(screen.getByRole("button", { name: "保存版本" }));

    expect(window.localStorage.getItem("creation-engine:design:generation-1")).toContain("http://api.test/media/result.png");
  });

  it("restores saved edits after reopening a portrait generation at its native size", async () => {
    const user = userEvent.setup();
    const generated = generationDesignDocument("portrait", "/media/portrait.png", 1728, 2304);
    const first = render(<EditorWorkspace initialDocument={generated} />);
    const position = screen.getByLabelText("X坐标");
    await user.clear(position);
    await user.type(position, "135");
    await user.click(screen.getByRole("button", { name: "保存版本" }));
    first.unmount();

    render(<EditorWorkspace initialDocument={generated} />);
    expect(screen.getByLabelText("X坐标")).toHaveValue(135);
    expect(screen.getByLabelText("宽度")).toHaveValue(1728);
    expect(screen.getByLabelText("高度")).toHaveValue(2304);
  });

  it("submits the design for review and downloads a PNG export", async () => {
    const user = userEvent.setup();
    const download = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    render(<EditorWorkspace initialDocument={designDocument} />);

    await user.click(screen.getByRole("button", { name: "标记待审核" }));
    expect(screen.getByText("已保存为待审核")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "导出" }));
    expect(await screen.findByText("PNG 已导出")).toBeInTheDocument();
    expect(download).toHaveBeenCalledOnce();
  });

  it("exports a generation with anonymous CORS enabled", async () => {
    const user = userEvent.setup();
    const generated = generationDesignDocument("generation-1", "http://api.test/media/result.png");
    const exportContext = mockCanvas();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    render(<EditorWorkspace initialDocument={generated} />);

    await user.click(screen.getByRole("button", { name: "导出" }));
    expect(await screen.findByText("PNG 已导出")).toBeInTheDocument();
    expect(exportContext.drawImage).toHaveBeenCalled();
    const exportedImage = exportContext.drawImage.mock.calls.at(-1)?.[0] as HTMLImageElement;
    expect(exportedImage.src).toBe("http://api.test/media/result.png");
    expect(exportedImage.crossOrigin).toBe("anonymous");
  });

  it("shows a recoverable error for an unknown generation without a sample image", () => {
    render(<EditorLoadError />);

    expect(screen.getByRole("heading", { name: "无法打开这张生成图" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "返回智能体" })).toHaveAttribute("href", "/");
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("applies zoom changes to the canvas size", async () => {
    const user = userEvent.setup();
    render(<EditorWorkspace initialDocument={designDocument} />);
    const canvas = screen.getByTestId("design-canvas");

    expect(canvas).toHaveStyle({ width: "544px" });
    await user.click(screen.getByRole("button", { name: "放大" }));

    expect(canvas).toHaveStyle({ width: "576px" });
  });

  it("keeps drafts and undo history per suite page and sets the export filename per page", async () => {
    const user = userEvent.setup();
    const filenames: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      filenames.push(this.download);
    });
    const adopted = { ...generationDesignDocument("adopted", "/media/adopted.png", 600, 800), title: "首图" };
    const draft = { ...generationDesignDocument("draft", "/media/draft.png", 900, 500), title: "详情图" };
    render(<EditorWorkspace initialDocument={draft} pages={[
      { document: adopted, draftOnly: false },
      { document: draft, draftOnly: true },
    ]} />);

    expect(screen.getByTestId("design-canvas")).toHaveStyle({ width: "612px", height: "340px" });
    const position = screen.getByLabelText("X坐标");
    await user.clear(position);
    await user.type(position, "83");
    await user.click(screen.getByRole("button", { name: "首图" }));
    expect(screen.getByLabelText("X坐标")).toHaveValue(0);
    expect(screen.getByRole("button", { name: "撤销" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "导出" }));
    await screen.findByText("PNG 已导出");

    await user.click(screen.getByRole("button", { name: "详情图" }));
    expect(screen.getByLabelText("X坐标")).toHaveValue(83);
    expect(screen.getByRole("button", { name: "撤销" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "保存版本" }));
    expect(JSON.parse(window.localStorage.getItem("creation-engine:design:draft") ?? "null").layers[0].x).toBe(83);
    expect(window.localStorage.getItem("creation-engine:design:adopted")).toBeNull();
    await user.click(screen.getByRole("button", { name: "导出草稿" }));
    await screen.findByText("草稿 PNG 已导出");
    expect(filenames).toEqual(["首图.png", "草稿-详情图.png"]);
  });

  it("paints the same wrapped, clipped, rotated and styled layers for preview and export", async () => {
    const user = userEvent.setup();
    const preview = mockCanvas();
    const exported = {
      ...preview,
      fillText: vi.fn(), clip: vi.fn(), strokeRect: vi.fn(), rotate: vi.fn(), rect: vi.fn(),
      shadowColor: "", shadowBlur: 0, shadowOffsetX: 0, shadowOffsetY: 0,
    };
    vi.mocked(HTMLCanvasElement.prototype.getContext).mockImplementation(function (this: HTMLCanvasElement) {
      return (this.className === "design-preview" ? preview : exported) as unknown as CanvasRenderingContext2D;
    });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    render(<EditorWorkspace initialDocument={{ ...designDocument, width: 50, height: 50, layers: [{
      ...designDocument.layers[0], x: 2, y: 3, width: 24, height: 21, content: "ABCDE", fontSize: 10, rotation: 30,
      border: { width: 2, color: "#222222" },
      shadow: { blur: 4, offsetX: 2, offsetY: 3, color: "#333333" },
    }] }} />);
    await user.click(screen.getByRole("button", { name: "导出" }));
    await screen.findByText("PNG 已导出");

    expect(preview.fillText.mock.calls.map(([text]) => text)).toEqual(["AB", "CD", "E"]);
    expect(exported.fillText.mock.calls).toEqual(preview.fillText.mock.calls);
    expect(exported.rect.mock.calls).toEqual(preview.rect.mock.calls);
    expect(exported.clip).toHaveBeenCalled();
    expect(exported.rotate).toHaveBeenCalledWith(Math.PI / 6);
    expect(exported.strokeRect).toHaveBeenCalled();
    expect(exported.strokeRect.mock.calls).toEqual(preview.strokeRect.mock.calls);
    expect(exported.shadowColor).toBe("#333333");
    expect(exported.shadowBlur).toBe(4);
  });

  it("opens and closes the layers drawer while keeping save controls available", async () => {
    const user = userEvent.setup();
    render(<EditorWorkspace initialDocument={designDocument} />);

    const open = screen.getByRole("button", { name: "打开图层" });
    expect(open).toHaveAttribute("aria-expanded", "false");
    await user.click(open);
    expect(open).toHaveAttribute("aria-expanded", "true");
    await user.click(screen.getByRole("button", { name: "副标题图层" }));
    await user.keyboard("{Escape}");
    expect(open).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("button", { name: "保存版本" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "标记待审核" })).toBeEnabled();
  });
});
