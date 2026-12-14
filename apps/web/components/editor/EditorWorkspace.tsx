"use client";

import type { DesignDocument, DesignLayer } from "@creation-engine/contracts";
import {
  ArrowLeft,
  ArrowDown,
  ArrowUp,
  BookOpen,
  Check,
  Download,
  Eye,
  EyeOff,
  ImageIcon,
  Layers3,
  Lock,
  Minus,
  Plus,
  Redo2,
  Save,
  Trash2,
  Type,
  Undo2,
  Unlock,
  X,
} from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { PointerEvent, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { downloadDesignPng, layerFont, paintDesign, type EditorImageCache } from "@/lib/editor-rendering";

interface DragState {
  id: string;
  pointerX: number;
  pointerY: number;
  layerX: number;
  layerY: number;
}

interface EditorPage {
  document: DesignDocument;
  draftOnly: boolean;
}

interface PageEdits {
  draft?: DesignDocument;
  selectedId?: string;
  notice?: string;
  history: DesignDocument[];
  forward: DesignDocument[];
}

const NO_EDITS: PageEdits = { history: [], forward: [] };

function subscribeToLocalVersions(callback: () => void) {
  window.addEventListener("storage", callback);
  return () => window.removeEventListener("storage", callback);
}

function restoredVersion(raw: string | null, initial: DesignDocument): DesignDocument {
  if (!raw) return initial;
  try {
    const saved = JSON.parse(raw) as DesignDocument;
    if (saved.id !== initial.id || !Number.isInteger(saved.version) || saved.version < initial.version
        || !Array.isArray(saved.layers)) return initial;
    const sameSize = saved.width === initial.width && saved.height === initial.height;
    const legacy = !initial.measurements && saved.width === 1024 && saved.height === 1024
      && initial.layers.length === 1 && initial.layers[0].id === "product";
    if (!sameSize && !legacy) return initial;
    const scaleX = initial.width / saved.width;
    const scaleY = initial.height / saved.height;
    return {
      ...saved, width: initial.width, height: initial.height,
      layers: saved.layers.map((layer) => {
        const original = initial.layers.find((item) => item.id === layer.id);
        const sourceUrl = original?.sourceUrl && layer.sourceUrl?.split("/").at(-1) === original.sourceUrl.split("/").at(-1)
          ? original.sourceUrl : layer.sourceUrl;
        return { ...layer, sourceUrl, x: Math.round(layer.x * scaleX), y: Math.round(layer.y * scaleY),
          width: Math.round(layer.width * scaleX), height: Math.round(layer.height * scaleY) };
      }),
    };
  } catch {}
  return initial;
}

export function EditorWorkspace({ initialDocument, draftOnly: initialDraft = false, pages, returnHref = "/" }: {
  initialDocument: DesignDocument; draftOnly?: boolean; pages?: EditorPage[]; returnHref?: string;
}) {
  const [activeId, setActiveId] = useState(initialDocument.id);
  const activePage = pages?.find((page) => page.document.id === activeId) ?? { document: initialDocument, draftOnly: initialDraft };
  const { document: original, draftOnly } = activePage;
  const storageKey = `creation-engine:design:${original.id}`;
  const stored = useSyncExternalStore(subscribeToLocalVersions, () => {
    try { return window.localStorage.getItem(storageKey); } catch { return null; }
  }, () => null);
  const [edits, setEdits] = useState<Record<string, PageEdits>>({});
  const { draft, selectedId, notice, history, forward } = edits[original.id] ?? NO_EDITS;
  const [zoom, setZoom] = useState(85);
  const [stageSize, setStageSize] = useState<{ width: number; height: number } | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [painted, setPainted] = useState<DesignDocument | null>(null);
  const drag = useRef<DragState | null>(null);
  const imageInput = useRef<HTMLInputElement | null>(null);
  const stageRef = useRef<HTMLElement | null>(null);
  const previewRef = useRef<HTMLCanvasElement | null>(null);
  const drawerButton = useRef<HTMLButtonElement | null>(null);
  const closeDrawer = useRef<HTMLButtonElement | null>(null);
  const images = useRef<EditorImageCache>(new Map());
  const document = useMemo(() => draft ?? restoredVersion(stored, original), [draft, stored, original]);
  const selected = document.layers.find((layer) => layer.id === selectedId) ?? document.layers[0];
  const selectedIndex = selected ? document.layers.indexOf(selected) : -1;
  const scale = Math.min(0.68, 720 / Math.max(document.width, document.height),
    (stageSize?.width ?? Infinity) / document.width, (stageSize?.height ?? Infinity) / document.height) * (zoom / 85);
  const updatePage = (update: (page: PageEdits) => PageEdits) =>
    setEdits((current) => ({ ...current, [original.id]: update(current[original.id] ?? NO_EDITS) }));
  const setDocument = (next: DesignDocument) => updatePage((page) => ({ ...page, draft: next }));
  const setSelectedId = (next: string) => updatePage((page) => ({ ...page, selectedId: next }));
  const setNotice = (next: string) => updatePage((page) => ({ ...page, notice: next }));
  const remember = () => {
    updatePage((page) => ({ ...page, history: [...page.history.slice(-29), document], forward: [] }));
  };

  useEffect(() => {
    const stage = stageRef.current;
    if (!stage || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) setStageSize({ width, height });
    });
    observer.observe(stage);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const preview = previewRef.current;
    if (!preview) return;
    let current = true;
    void paintDesign(preview, document, images.current, () => current)
      .then(() => { if (current) setPainted(document); })
      .catch(() => { if (current) setPainted(null); });
    return () => { current = false; };
  }, [document]);

  function closeLayers() {
    setDrawerOpen(false);
    drawerButton.current?.focus();
  }

  useEffect(() => {
    if (!drawerOpen) return;
    closeDrawer.current?.focus();
    const onEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeLayers();
    };
    window.addEventListener("keydown", onEscape);
    return () => window.removeEventListener("keydown", onEscape);
  }, [drawerOpen]);

  const updateLayer = (id: string, change: Partial<DesignLayer>, undoable = true) => {
    updatePage((page) => {
      const base = page.draft ?? document;
      if (!base.layers.some((layer) => layer.id === id)) return page;
      return { ...page,
        history: undoable ? [...page.history.slice(-29), base] : page.history,
        forward: undoable ? [] : page.forward,
        draft: { ...base, reviewStatus: "DRAFT",
          layers: base.layers.map((layer) => layer.id === id ? { ...layer, ...change } : layer),
        },
      };
    });
  };

  const beginDrag = (event: PointerEvent, layer: DesignLayer) => {
    setSelectedId(layer.id);
    if (layer.locked) return;
    remember();
    drag.current = { id: layer.id, pointerX: event.clientX, pointerY: event.clientY, layerX: layer.x, layerY: layer.y };
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const moveDrag = (event: PointerEvent) => {
    const active = drag.current;
    if (!active) return;
    updateLayer(active.id, {
      x: Math.round(active.layerX + (event.clientX - active.pointerX) / scale),
      y: Math.round(active.layerY + (event.clientY - active.pointerY) / scale),
    }, false);
  };

  const save = (reviewStatus: DesignDocument["reviewStatus"], message?: string) => {
    const next = { ...document, reviewStatus, version: document.version + 1 };
    try {
      window.localStorage.setItem(storageKey, JSON.stringify(next));
      setDocument(next);
      setNotice(message ?? `版本 ${next.version} 已保存`);
    } catch {
      setNotice("保存失败，请检查浏览器存储空间");
    }
  };

  const addText = () => {
    const id = crypto.randomUUID();
    remember();
    const layers = document.layers.slice();
    const afterWatermark = layers.findIndex((layer) => layer.id === "ai-label") + 1;
    layers.splice(afterWatermark, 0, {
      id, name: "文字", type: "text", content: "输入文案", x: 40, y: 40,
      width: Math.max(1, document.width - 80), height: 80, visible: true, locked: false, opacity: 100,
    });
    setDocument({ ...document, reviewStatus: "DRAFT", layers });
    setSelectedId(id);
  };

  const canMove = (offset: -1 | 1) => Boolean(selected && !selected.locked
    && document.layers[selectedIndex + offset] && document.layers[selectedIndex + offset].id !== "ai-label");

  const moveLayer = (offset: -1 | 1) => {
    if (!canMove(offset)) return;
    const layers = document.layers.slice();
    const [layer] = layers.splice(selectedIndex, 1);
    layers.splice(selectedIndex + offset, 0, layer);
    remember();
    setDocument({ ...document, reviewStatus: "DRAFT", layers });
  };

  const removeLayer = () => {
    if (!selected || selected.locked) return;
    const layers = document.layers.filter((layer) => layer.id !== selected.id);
    remember();
    setDocument({ ...document, reviewStatus: "DRAFT", layers });
    setSelectedId(layers[Math.min(selectedIndex, layers.length - 1)]?.id ?? "");
  };

  const changeImage = async (file: File | undefined) => {
    if (!file || selected?.type !== "image" || selected.locked) return;
    if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 30 * 1024 * 1024) {
      setNotice("请选择 30MB 以内的 PNG、JPEG 或 WebP 图片");
      return;
    }
    const reader = new FileReader();
    reader.onerror = () => setNotice("无法读取图片");
    reader.onload = () => {
      const src = String(reader.result);
      const image = new window.Image();
      image.src = src;
      void image.decode().then(() => updateLayer(selected.id, { sourceUrl: src }))
        .catch(() => setNotice("无法读取图片"));
    };
    reader.readAsDataURL(file);
  };

  const undo = () => {
    const previous = history.at(-1);
    if (!previous) return;
    updatePage((page) => ({ ...page, forward: [...forward, document], history: history.slice(0, -1),
      draft: { ...previous, version: document.version, reviewStatus: "DRAFT" } }));
  };

  const redo = () => {
    const next = forward.at(-1);
    if (!next) return;
    updatePage((page) => ({ ...page, history: [...history, document], forward: forward.slice(0, -1),
      draft: { ...next, version: document.version, reviewStatus: "DRAFT" } }));
  };

  const prepareExport = async () => {
    try {
      await downloadDesignPng(draftOnly ? { ...document, title: "草稿-" + document.title } : document, images.current);
      setNotice(draftOnly ? "草稿 PNG 已导出" : "PNG 已导出");
    } catch {
      setNotice("导出失败，请重试");
    }
  };

  return (
    <div className="editor-shell">
      <aside className="editor-global-nav" aria-label="编辑器全局导航">
        <span className="editor-logo">Z</span>
        <Link href="/" aria-label="返回智能体"><ArrowLeft size={20} /></Link>
        <span className="active" aria-label="设计编辑" aria-current="page"><Layers3 size={20} /></span>
        <Link href="/learning" aria-label="学习中心"><BookOpen size={20} /></Link>
      </aside>
      <div className="editor-app">
        <header className="editor-brandbar"><strong>造物引擎</strong><Link className="editor-mobile-learning" href="/learning" aria-label="学习中心"><BookOpen size={17} /></Link></header>
        <div className="editor-toolbar">
          <div className="editor-doc-title"><Link href={returnHref} aria-label="返回项目"><ArrowLeft size={18} /><span>返回项目</span></Link><i /><strong>{document.title}{draftOnly ? " · 草稿" : ""}</strong></div>
          <div className="tool-group">
            <button type="button" onClick={addText}><Type size={20} /><span>添加文字</span></button>
            <button type="button" disabled={selected?.type !== "image" || selected.locked}
              onClick={() => imageInput.current?.click()}><ImageIcon size={20} /><span>替换图片</span></button>
            <button className="editor-drawer-open" ref={drawerButton} type="button" aria-label="打开图层"
              aria-controls="editor-inspector" aria-expanded={drawerOpen} onClick={() => setDrawerOpen(true)}>
              <Layers3 size={20} /><span>图层</span>
            </button>
            <input ref={imageInput} type="file" hidden accept="image/png,image/jpeg,image/webp"
              onChange={(event) => { void changeImage(event.target.files?.[0]); event.target.value = ""; }} />
          </div>
          <div className="editor-actions">
            <button type="button" title="版本保存在此浏览器" onClick={() => save(document.reviewStatus)}><Save size={17} />保存版本</button>
            <button type="button" title="审核状态保存在此浏览器" onClick={() => save("NEEDS_REVIEW", "已保存为待审核")}>
              <Check size={17} />标记待审核
            </button>
            <button className="primary-button" type="button" onClick={() => void prepareExport()}><Download size={17} />{draftOnly ? "导出草稿" : "导出"}</button>
          </div>
        </div>

        <div className={`editor-workspace${pages && pages.length > 1 ? " has-pages" : ""}`}>
          {pages && pages.length > 1 ? <nav className="page-rail" aria-label="套图页面">
            <div className="panel-title"><h2>页面</h2></div>
            <div className="page-list">
              {pages.map((page) => {
                const thumbnail = page.document.layers[0]?.sourceUrl;
                return (
                  <button className={`page-thumb${page.document.id === original.id ? " active" : ""}`} type="button"
                    key={page.document.id} aria-current={page.document.id === original.id ? "page" : undefined}
                    aria-label={page.document.title} onClick={() => { drag.current = null; setActiveId(page.document.id); }}>
                    <span className="page-thumb-image">{thumbnail ? <Image unoptimized alt="" src={thumbnail} width={38} height={38} /> : null}</span>
                    <span><strong>{page.document.title}</strong>{page.draftOnly ? <small>草稿</small> : null}</span>
                  </button>
                );
              })}
            </div>
          </nav> : null}
          <main className="canvas-stage" ref={stageRef} onPointerMove={moveDrag} onPointerUp={() => { drag.current = null; }}
            onPointerCancel={() => { drag.current = null; }}>
            <div className="canvas-quickbar"><button aria-label="撤销" type="button" disabled={!history.length} onClick={undo}><Undo2 size={17} /></button><button aria-label="重做" type="button" disabled={!forward.length} onClick={redo}><Redo2 size={17} /></button></div>
            <div className={`design-canvas${painted === document ? " is-painted" : ""}`} data-testid="design-canvas"
              style={{ width: Math.round(document.width * scale), height: Math.round(document.height * scale) }}>
              {/* The same pixel renderer powers preview and export. DOM layers carry selection and pointer controls. */}
              <canvas className="design-preview" aria-hidden="true" ref={previewRef} />
              {document.layers.toReversed().map((layer) => {
                if (!layer.visible) return null;
                const style = {
                  left: layer.x * scale,
                  top: layer.y * scale,
                  width: layer.width * scale,
                  height: layer.height * scale,
                  opacity: layer.opacity / 100,
                  transform: layer.rotation ? `rotate(${layer.rotation}deg)` : undefined,
                };
                const className = `canvas-layer ${selected?.id === layer.id ? "selected" : ""} ${layer.type}`;
                if (layer.type === "background") return <div className={className}
                  style={{ ...style, borderRadius: layer.shape === "ellipse" ? "50%" : undefined }}
                  key={layer.id} onPointerDown={(event) => beginDrag(event, layer)}>
                  <span className="layer-fallback" style={{ background: layer.color ?? "#fbe7ea" }} />
                </div>;
                if (layer.type === "image") return <div className={className} style={style} key={layer.id} onPointerDown={(event) => beginDrag(event, layer)}>{layer.sourceUrl ? <img src={layer.sourceUrl} crossOrigin="anonymous" alt="智能体生成的商品图" /> : null}</div>;
                const font = layerFont(layer);
                return <div className={className} style={{ ...style, color: layer.color ?? "#2d2634", fontSize: font.size * scale, fontWeight: font.weight }}
                  key={layer.id} onPointerDown={(event) => beginDrag(event, layer)}><span className="layer-fallback">{layer.content}</span></div>;
              })}
            </div>
          </main>

          {drawerOpen ? <button className="editor-drawer-backdrop" type="button" tabIndex={-1}
            aria-label="关闭图层抽屉" onClick={closeLayers} /> : null}
          <aside id="editor-inspector" className={`inspector${drawerOpen ? " drawer-open" : ""}`} aria-label="图层">
            <div className="panel-title"><h2>图层</h2>
              <button className="editor-drawer-close" ref={closeDrawer} type="button" aria-label="关闭图层" onClick={closeLayers}>
                <X size={18} />
              </button>
            </div>
            <div className="layer-list" role="group" aria-label="图层列表">
              {document.layers.map((layer) => (
                <div className={`layer-row ${selected?.id === layer.id ? "active" : ""}`} key={layer.id}>
                  <button aria-label={`${layer.name}图层`} className="layer-select" type="button" onClick={() => setSelectedId(layer.id)}><span>{layer.type === "text" ? "T" : <ImageIcon size={16} />}</span><strong>{layer.name}</strong></button>
                  <button aria-label={`${layer.visible ? "隐藏" : "显示"}${layer.name}`} type="button" disabled={layer.id === "ai-label"} onClick={() => updateLayer(layer.id, { visible: !layer.visible })}>{layer.visible ? <Eye size={16} /> : <EyeOff size={16} />}</button>
                  <button aria-label={`${layer.locked ? "解锁" : "锁定"}${layer.name}`} type="button" disabled={layer.id === "ai-label"} onClick={() => updateLayer(layer.id, { locked: !layer.locked })}>{layer.locked ? <Lock size={15} /> : <Unlock size={15} />}</button>
                </div>
              ))}
            </div>
            {selected ? <div className="inspector-properties">
              <h2>属性</h2>
              <strong data-testid="selected-layer-name">{selected.name}</strong>
              <div className="editor-layer-actions">
                <button type="button" aria-label="上移图层" title="上移图层" disabled={!canMove(-1)} onClick={() => moveLayer(-1)}><ArrowUp size={16} /></button>
                <button type="button" aria-label="下移图层" title="下移图层" disabled={!canMove(1)} onClick={() => moveLayer(1)}><ArrowDown size={16} /></button>
                <button type="button" aria-label="删除图层" title="删除图层" disabled={selected.locked} onClick={removeLayer}><Trash2 size={16} /></button>
              </div>
              {selected.type === "text" ? <label>文案<textarea aria-label="文案" value={selected.content ?? ""}
                disabled={selected.locked} onChange={(event) => updateLayer(selected.id, { content: event.target.value })} /></label> : null}
              {selected.type !== "image" ? <label className="editor-color">颜色<input type="color" aria-label="颜色"
                value={selected.color ?? (selected.type === "text" ? "#2d2634" : "#fbe7ea")}
                disabled={selected.locked} onChange={(event) => updateLayer(selected.id, { color: event.target.value })} /></label> : null}
              <div className="property-grid">
                <label>X<input aria-label="X坐标" type="number" disabled={selected.locked} value={selected.x} onChange={(event) => updateLayer(selected.id, { x: Number(event.target.value) })} /></label>
                <label>Y<input aria-label="Y坐标" type="number" disabled={selected.locked} value={selected.y} onChange={(event) => updateLayer(selected.id, { y: Number(event.target.value) })} /></label>
                <label>W<input aria-label="宽度" type="number" min={0} disabled={selected.locked} value={selected.width} onChange={(event) => updateLayer(selected.id, { width: Math.max(0, Number(event.target.value)) })} /></label>
                <label>H<input aria-label="高度" type="number" min={0} disabled={selected.locked} value={selected.height} onChange={(event) => updateLayer(selected.id, { height: Math.max(0, Number(event.target.value)) })} /></label>
                <label><span>旋转角度</span><input aria-label="旋转角度" type="number" disabled={selected.locked}
                  placeholder="0" value={selected.rotation ?? ""} onChange={(event) => updateLayer(selected.id, {
                    rotation: event.target.value ? event.target.valueAsNumber : undefined,
                  })} /></label>
                {selected.type === "text" ? <label><span>字号</span><input aria-label="字号" type="number" min={1} max={8192}
                  disabled={selected.locked} value={selected.fontSize === 0 ? "" : layerFont(selected).size}
                  onChange={(event) => updateLayer(selected.id, { fontWeight: layerFont(selected).weight,
                    fontSize: Math.min(8192, Math.max(0, Number(event.target.value))) })}
                  onBlur={() => { if (selected.fontSize === 0) updateLayer(selected.id, { fontSize: layerFont(selected).size }, false); }} /></label> : null}
              </div>
              <label className="opacity-control">不透明度<div><input aria-label="不透明度" type="range" min="0" max="100"
                disabled={selected.locked} value={selected.opacity} onChange={(event) => updateLayer(selected.id, { opacity: Number(event.target.value) })} /><output>{selected.opacity}%</output></div></label>
            </div> : null}
          </aside>
        </div>

        <footer className="editor-statusbar">
          <span>{document.width} × {document.height} · 版本 {document.version}{document.reviewStatus === "NEEDS_REVIEW" ? " · 待审核" : ""}</span>
          {notice ? <strong role="status">{notice}</strong> : <span />}
          <div><button aria-label="缩小" type="button" onClick={() => setZoom((value) => Math.max(40, value - 5))}><Minus size={16} /></button><span>{zoom}%</span><button aria-label="放大" type="button" onClick={() => setZoom((value) => Math.min(150, value + 5))}><Plus size={16} /></button></div>
        </footer>
      </div>
    </div>
  );
}

