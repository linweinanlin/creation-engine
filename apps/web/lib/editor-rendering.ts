import type { DesignDocument, DesignLayer } from "@creation-engine/contracts";

const fontFamily = '"Microsoft YaHei", sans-serif';
const words = new Intl.Segmenter("zh-CN", { granularity: "word" });
const graphemes = new Intl.Segmenter("zh-CN", { granularity: "grapheme" });

export function layerFont(layer: DesignLayer) {
  return {
    size: layer.fontSize || (layer.id === "title" ? 68 : 34),
    weight: layer.fontWeight ?? (layer.fontSize ? 400 : layer.id === "title" ? 760 : 450),
  };
}

function wrapLine(context: CanvasRenderingContext2D, text: string, width: number): string[] {
  const lines: string[] = [];
  let line = "";
  for (const { segment } of words.segment(text)) {
    if (context.measureText(line + segment).width <= width) {
      line += segment;
      continue;
    }
    if (line) lines.push(line);
    line = "";
    if (context.measureText(segment).width <= width) {
      line = segment.trimStart();
      continue;
    }
    for (const { segment: character } of graphemes.segment(segment)) {
      if (line && context.measureText(line + character).width > width) {
        lines.push(line);
        line = "";
      }
      line += character;
    }
  }
  lines.push(line);
  return lines;
}

function paintLayer(context: CanvasRenderingContext2D, layer: DesignLayer, image?: HTMLImageElement) {
  const { x, y, width, height } = layer;
  const ellipse = layer.type === "background" && layer.shape === "ellipse";
  context.save();
  context.globalAlpha = layer.opacity / 100;
  if (layer.rotation) {
    context.translate(x + width / 2, y + height / 2);
    context.rotate(layer.rotation * Math.PI / 180);
    context.translate(-(x + width / 2), -(y + height / 2));
  }
  if (layer.shadow) {
    context.shadowColor = layer.shadow.color;
    context.shadowBlur = layer.shadow.blur;
    context.shadowOffsetX = layer.shadow.offsetX;
    context.shadowOffsetY = layer.shadow.offsetY;
  }

  if (layer.type === "text") {
    const font = layerFont(layer);
    context.save();
    context.beginPath();
    context.rect(x, y, width, height);
    context.clip();
    context.fillStyle = layer.color ?? "#2d2634";
    context.font = `${font.weight} ${font.size}px ${fontFamily}`;
    context.textBaseline = "top";
    const lineHeight = font.size * 1.04;
    const visibleLines = Math.ceil(height / lineHeight);
    (layer.content ?? "").split(/\r?\n/).flatMap((line) => wrapLine(context, line, width))
      .slice(0, visibleLines).forEach((line, index) => context.fillText(line, x, y + index * lineHeight));
    context.restore();
  } else if (layer.type === "image") {
    if (image) context.drawImage(image, x, y, width, height);
  } else {
    context.fillStyle = layer.color ?? "#fbe7ea";
    if (ellipse) {
      context.beginPath();
      context.ellipse(x + width / 2, y + height / 2, width / 2, height / 2, 0, 0, Math.PI * 2);
      context.fill();
    } else {
      context.fillRect(x, y, width, height);
    }
  }

  if (layer.border?.width) {
    context.strokeStyle = layer.border.color;
    context.lineWidth = Math.min(layer.border.width, width, height);
    const inset = context.lineWidth / 2;
    if (ellipse) {
      context.beginPath();
      context.ellipse(x + width / 2, y + height / 2, width / 2 - inset, height / 2 - inset, 0, 0, Math.PI * 2);
      context.stroke();
    } else {
      context.strokeRect(x + inset, y + inset, width - 2 * inset, height - 2 * inset);
    }
  }
  context.restore();
}

export type EditorImageCache = Map<string, Promise<HTMLImageElement>>;

function loadImage(source: string, cache: EditorImageCache): Promise<HTMLImageElement> {
  const existing = cache.get(source);
  if (existing) return existing;
  const image = new window.Image();
  image.crossOrigin = "anonymous";
  image.src = source;
  const loaded = image.decode().then(() => image).catch((error) => {
    cache.delete(source);
    throw error;
  });
  cache.set(source, loaded);
  return loaded;
}

export async function paintDesign(
  canvas: HTMLCanvasElement, design: DesignDocument, cache: EditorImageCache, isCurrent = () => true,
) {
  const context = canvas.getContext("2d");
  if (!context) throw new Error("Canvas is unavailable");
  const layers = design.layers.toReversed().filter((layer) => layer.visible && layer.width > 0 && layer.height > 0);
  const sources = [...new Set(layers.flatMap((layer) => layer.type === "image" && layer.sourceUrl ? [layer.sourceUrl] : []))];
  const images = new Map(await Promise.all(sources.map(async (source) => [source, await loadImage(source, cache)] as const)));
  if (!isCurrent()) return;
  if (canvas.width !== design.width) canvas.width = design.width;
  if (canvas.height !== design.height) canvas.height = design.height;
  context.clearRect(0, 0, design.width, design.height);
  for (const layer of layers) paintLayer(context, layer, images.get(layer.sourceUrl ?? ""));
}

export async function downloadDesignPng(design: DesignDocument, cache: EditorImageCache) {
  const canvas = window.document.createElement("canvas");
  await paintDesign(canvas, design, cache);
  const link = window.document.createElement("a");
  link.href = canvas.toDataURL("image/png");
  link.download = `${design.title.replace(/[\\/:*?"<>|]/g, "-")}.png`;
  link.click();
}
