import type { DesignDocument } from "@creation-engine/contracts";

export const designDocument: DesignDocument = {
  id: "design-1",
  title: "轻盈塑形内衣春季上新套图",
  width: 800,
  height: 1000,
  version: 1,
  reviewStatus: "DRAFT",
  layers: [
    { id: "title", name: "主标题", type: "text", visible: true, locked: false, x: 72, y: 86, width: 520, height: 165, opacity: 100, content: "轻盈支撑\n自在呼吸" },
    { id: "subtitle", name: "副标题", type: "text", visible: true, locked: false, x: 76, y: 270, width: 300, height: 62, opacity: 100, content: "春季舒适系列" },
    { id: "product", name: "商品主体", type: "image", visible: true, locked: false, x: 180, y: 360, width: 570, height: 500, opacity: 100, sourceUrl: "/samples/lingerie.png" },
    { id: "background", name: "柔光背景", type: "background", visible: true, locked: true, x: 0, y: 0, width: 800, height: 1000, opacity: 100 },
  ],
};

export function generationDesignDocument(
  id: string, sourceUrl: string, width = 1024, height = 1024,
): DesignDocument {
  return {
    id,
    title: "智能体生成商品图",
    width,
    height,
    version: 1,
    reviewStatus: "DRAFT",
    layers: [
      { id: "product", name: "生成结果", type: "image", visible: true, locked: false, x: 0, y: 0, width, height, opacity: 100, sourceUrl },
    ],
  };
}

