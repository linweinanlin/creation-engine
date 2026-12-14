import { EditorWorkspace } from "@/components/editor/EditorWorkspace";
import { EditorLoadError } from "@/components/editor/EditorLoadError";
import { loadGeneration } from "@/lib/agent-api";
import { generationDesignDocument } from "@/lib/editor-data";
import type { DesignDocument } from "@creation-engine/contracts";

export default async function EditorPage({ params }: { params: Promise<{ id: string }> }) {
  let document: DesignDocument | null = null;
  try {
    const { id } = await params;
    const generation = await loadGeneration(id, undefined, undefined, true);
    if (generation.deliverable && generation.outputAsset) {
      const [width, height] = generation.size.split("x").map(Number);
      const mediaUrl = `/editor-media/${encodeURIComponent(generation.outputAsset.opaqueName)}`;
      document = generation.design ?? generationDesignDocument(generation.id, mediaUrl,
        generation.outputSize?.width ?? (width || 1024), generation.outputSize?.height ?? (height || 1024));
    }
  } catch {}
  return document ? <EditorWorkspace key={document.id} initialDocument={document} /> : <EditorLoadError />;
}

