import { ImagePlus, Paperclip, Send, X } from "lucide-react";
import { useEffect, useState } from "react";
import type { previewPromotionLayout } from "@/lib/agent-api";

interface AgentComposerProps {
  value: string;
  onChange: (value: string) => void;
  attachment: File | null;
  onAttachment: (file: File | null) => void;
  styleReference: File | null;
  onStyleReference: (file: File | null) => void;
  error: string | null;
  ready: boolean;
  disabled: boolean;
  busy: boolean;
  onSend: () => void;
  onLocalWhite?: () => void;
  onClearGenerationTarget?: () => void;
  onPreviewLayout: typeof previewPromotionLayout;
}

function AttachmentPreview({ file, alt, label, onRemove, busy }: {
  file: File; alt: string; label: string; onRemove: () => void; busy: boolean;
}) {
  const [preview, setPreview] = useState<{ file: File; url: string } | null>(null);
  useEffect(() => {
    const url = URL.createObjectURL(file);
    let disposed = false;
    queueMicrotask(() => { if (!disposed) setPreview({ file, url }); });
    return () => {
      disposed = true;
      URL.revokeObjectURL(url);
    };
  }, [file]);
  return <div className="attachment-preview">
    {preview?.file === file ? <img src={preview.url} alt={alt} /> : null}
    <small>{label}</small>
    <button type="button" onClick={onRemove} disabled={busy} aria-label={label === "商品图" ? "移除附件" : "移除风格参考图"}><X size={14} /></button>
  </div>;
}

export function AgentComposer({
  value, onChange, attachment, onAttachment, styleReference, onStyleReference,
  error, ready, disabled, busy, onSend, onLocalWhite, onClearGenerationTarget, onPreviewLayout,
}: AgentComposerProps) {
  const missingProduct = Boolean(styleReference && !attachment);
  const [preview, setPreview] = useState<{ text: string; layout: Awaited<ReturnType<typeof previewPromotionLayout>> }>();
  const [previewError, setPreviewError] = useState<{ text: string; message: string }>();
  const [previewLoading, setPreviewLoading] = useState(false);
  const showPreview = /促销|大促|活动主图|优惠主图|活动图/.test(value);
  const layout = preview?.text === value ? preview.layout : undefined;

  const loadPreview = async () => {
    if (layout) {
      setPreview(undefined);
      return;
    }
    const text = value;
    setPreviewLoading(true);
    setPreviewError(undefined);
    try {
      setPreview({ text, layout: await onPreviewLayout(text) });
    } catch (reason) {
      setPreviewError({ text, message: reason instanceof Error ? reason.message : "无法预览版式" });
    } finally {
      setPreviewLoading(false);
    }
  };
  return <div className="agent-composer-wrap">
    {attachment || styleReference ? <div className="attachment-tools">
      {attachment ? <AttachmentPreview file={attachment} alt="待发送附件预览" label="商品图" onRemove={() => onAttachment(null)} busy={busy} /> : null}
      {styleReference ? <AttachmentPreview file={styleReference} alt="风格参考图预览" label="风格参考图" onRemove={() => onStyleReference(null)} busy={busy} /> : null}
      {attachment?.type === "image/png" && !styleReference && onLocalWhite ? <div className="local-white-action">
        <button type="button" disabled={busy} onClick={onLocalWhite}>本地做白底</button>
        <small>使用已抠图的透明底 PNG</small>
      </div> : null}
    </div> : null}
    {error ? <p className="composer-error" role="alert">{error}</p> : null}
    <div className="agent-composer with-reference">
      <div className="upload-slots">
        <label className="attach-button"><Paperclip size={16} />商品图
          <input aria-label="上传商品图" type="file" accept="image/png,image/jpeg,image/webp" disabled={!ready || busy} onChange={(event) => { const file = event.currentTarget.files?.[0]; if (file) onAttachment(file); event.currentTarget.value = ""; }} />
        </label>
        <label className="attach-button"><ImagePlus size={16} />风格参考图
          <input aria-label="上传风格参考图" type="file" accept="image/png,image/jpeg,image/webp" disabled={!ready || busy} onChange={(event) => { const file = event.currentTarget.files?.[0]; if (file) onStyleReference(file); event.currentTarget.value = ""; }} />
        </label>
        {onClearGenerationTarget ? <button className="attach-button" type="button" disabled={busy}
          onClick={onClearGenerationTarget} aria-label="取消选图"><X size={16} />修改已选图片</button> : null}
      </div>
      <textarea aria-label="图片需求" value={value} disabled={busy} onChange={(event) => onChange(event.target.value)} placeholder={styleReference ? "描述想借鉴的构图、配色、卖点排版，填写真实价格与文案…" : "描述你想生成或修改的商品图…"} rows={2} />
      {layout ? <div className="promotion-preview">
        <div className="promotion-preview-canvas" aria-hidden="true"
          style={{ aspectRatio: layout.aspectRatio.replace(":", "/"), borderColor: layout.borderColor }}>
          {layout.showPlatform ? <span className="promotion-preview-platform">展台</span> : null}
          <span className="promotion-preview-product" style={{ height: `${layout.productPercent}%`, top: `${(100 - layout.productPercent - layout.footerPercent) / 2}%` }}>商品</span>
          <div className="promotion-preview-footer" style={{ height: `${layout.footerPercent}%`, background: layout.footerColor }}>
            <span style={{ background: layout.accentColor }}>{layout.price}</span>
            <span style={{ background: layout.accentColor }}>{layout.activity}</span>
            <strong>{layout.title}</strong>
          </div>
        </div>
        <div><strong>布局示意 · {layout.aspectRatio}</strong>
          <p>商品高度 {layout.productPercent}% · 促销区 {layout.footerPercent}%{layout.showPlatform ? " · 含展台" : ""}</p>
          {layout.title ? <p>标题「{layout.title}」</p> : null}
          <small>修改描述后可重新预览</small>
        </div>
      </div> : null}
      {previewError?.text === value ? <p className="composer-error" role="alert">{previewError.message}</p> : null}
      <div className="composer-meta">
        <div className="composer-options">
          <small>{missingProduct ? "请再上传商品原图" : "每次任务最多 2 张；首图通过即停止"}</small>
          {showPreview ? <button className="promotion-preview-toggle" type="button" disabled={busy || previewLoading}
            aria-expanded={Boolean(layout)} onClick={() => void loadPreview()}>{previewLoading ? "解析版式…" : layout ? "收起预览" : "预览促销版式"}</button> : null}
        </div>
        <button type="button" onClick={onSend} disabled={disabled || busy || !value.trim() || missingProduct}><Send size={17} />{busy ? "发送中" : "发送"}</button>
      </div>
    </div>
  </div>;
}
