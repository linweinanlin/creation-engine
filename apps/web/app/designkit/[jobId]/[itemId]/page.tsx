import { EditorLoadError } from "@/components/editor/EditorLoadError";
import { EditorWorkspace } from "@/components/editor/EditorWorkspace";
import { designKitApi } from "@/lib/designkit-api";
import { generationDesignDocument } from "@/lib/editor-data";

export default async function DesignKitEditor({ params }: { params: Promise<{ jobId: string; itemId: string }> }) {
  const { jobId, itemId } = await params;
  const suite = await designKitApi.load(jobId).catch(() => null);
  if (!suite?.items.some((item) => item.id === itemId)) return <EditorLoadError />;
  const pages = await Promise.all(suite.items.map(async ({ id }) => {
    const item = await designKitApi.loadItem(jobId, id).catch(() => null);
    if (!item) return null;
    const source = `/editor-media/${encodeURIComponent(item.opaqueName)}`;
    const document = generationDesignDocument(item.id, source, item.width, item.height);
    return { document: { ...document, title: item.label }, draftOnly: !item.adopted };
  }));
  const availablePages = pages.filter((page) => page !== null);
  const initial = availablePages.find((page) => page.document.id === itemId);
  if (!initial) return <EditorLoadError />;
  const missing = suite.items.length - availablePages.length;
  return <>
    {missing ? <p className="designkit-alert" role="alert">有 {missing} 张成图暂时无法读取，已从页面列表移除；可返回套图列表重新查询。</p> : null}
    <EditorWorkspace key={itemId} initialDocument={initial.document}
      pages={availablePages} returnHref="/designkit" />
  </>;
}
