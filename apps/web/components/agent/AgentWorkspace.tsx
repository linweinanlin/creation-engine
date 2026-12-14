"use client";
import { CircleCheck, LoaderCircle } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import type { AgentCapability, AgentGeneration, AgentSession, AgentSessionDetail } from "@creation-engine/contracts";
import * as client from "@/lib/agent-api";
import { usePolling } from "@/lib/usePolling";
import { AgentComposer } from "./AgentComposer";
import { ConversationSidebar } from "./ConversationSidebar";
import { MessageList } from "./MessageList";

export type AgentWorkspaceApi = Pick<typeof client,
  "loadCapability" | "listSessions" | "createSession" | "loadSession" | "sendMessage" |
  "sendGenerationAction" | "sendLocalWhiteBackground" | "sendWithStyleReference" | "loadGeneration" |
  "agentMediaUrl" | "retryGenerationQuality" | "adoptGeneration" | "previewPromotionLayout">;
const defaultApi: AgentWorkspaceApi = client;
const continuePrefix = "继续修改这张图：";

export function AgentWorkspace({ api = defaultApi }: { api?: AgentWorkspaceApi }) {
  const [capability, setCapability] = useState<AgentCapability | null>(null), [sessions, setSessions] = useState<AgentSession[]>([]), [activeId, setActiveId] = useState<string | null>(null), [detail, setDetail] = useState<AgentSessionDetail | null>(null);
  const [composer, setComposer] = useState(""), [attachment, setAttachment] = useState<File | null>(null), [error, setError] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const [styleReference, setStyleReference] = useState<File | null>(null);
  const [editTarget, setEditTarget] = useState<string | null>(null);
  const submitting = useRef(false);
  const sessionRequest = useRef(0);
  const selectSession = useCallback(async (id: string) => {
    const request = ++sessionRequest.current;
    setActiveId(id);
    setError(null);
    try {
      const next = await api.loadSession(id);
      if (request === sessionRequest.current) setDetail(next);
    } catch (reason) {
      if (request === sessionRequest.current) setError(reason instanceof Error ? reason.message : "无法加载会话");
    }
  }, [api]);
  useEffect(() => { let cancelled = false; Promise.all([api.loadCapability(), api.listSessions()]).then(async ([cap, items]) => { if (cancelled) return; setCapability(cap); setSessions(items); if (items[0]) { await selectSession(items[0].id); return; } const created = await api.createSession("新对话"); if (cancelled) return; setSessions([created]); setActiveId(created.id); setDetail({ session: created, messages: [], toolCalls: [], generations: [] }); }).catch((reason) => { if (!cancelled) setError(reason instanceof Error ? reason.message : "无法加载智能体"); }); return () => { cancelled = true; }; }, [api, selectSession]);
  const activeDetail = detail?.session.id === activeId ? detail : null;
  const activeGenerations = activeDetail?.generations.filter((item) => (
    item.status === "QUEUED" || item.status === "RUNNING" || item.qualityStatus === "REVIEWING" || item.qualityStatus === "REPAIRING"
  )) ?? [];
  const polling = usePolling({
    scope: activeGenerations.length ? activeId : null,
    intervalMs: 2000,
    async poll(isCurrent) {
      const finished: string[] = [];
      const results = await Promise.allSettled(activeGenerations.map(async (generation) => {
        const updated = await api.loadGeneration(generation.id);
        if (!isCurrent() || updated.sessionId !== activeId || updated.id !== generation.id) return;
        setDetail((current) => current?.session.id === activeId ? {
          ...current,
          generations: current.generations.map((item) => item.id === updated.id && item.updatedAt <= updated.updatedAt ? updated : item),
        } : current);
        if (updated.status === "COMPLETED" || updated.status === "FAILED") finished.push(updated.id);
      }));
      if (finished.length) {
        void api.listSessions().then((items) => { if (isCurrent()) setSessions(items); }).catch(() => undefined);
      }
      const failure = results.find((result) => result.status === "rejected");
      if (failure) throw failure.reason;
    },
  });
  const clearEditTarget = () => {
    setEditTarget(null);
    setComposer((current) => current.startsWith(continuePrefix) ? current.slice(continuePrefix.length) : current);
  };
  const createNew = async () => {
    clearEditTarget();
    const request = ++sessionRequest.current;
    try {
      const created = await api.createSession("新对话");
      setSessions((current) => [created, ...current]);
      if (request !== sessionRequest.current) return;
      setError(null);
      setActiveId(created.id);
      setDetail({ session: created, messages: [], toolCalls: [], generations: [] });
    } catch (reason) {
      if (request === sessionRequest.current) setError(reason instanceof Error ? reason.message : "无法创建会话");
    }
  };
  const submitTurn = async (sessionId: string, submit: () => ReturnType<typeof client.sendMessage>, clearComposer: boolean) => {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError(null);
    try {
      const turn = await submit();
      setDetail((current) => current?.session.id === sessionId ? {
        ...current,
        messages: [...current.messages, turn.userMessage, turn.assistantMessage],
        toolCalls: [...current.toolCalls, ...turn.toolCalls],
        generations: turn.generation ? [...current.generations, turn.generation] : current.generations,
      } : current);
      if (!turn.generation && (styleReference || turn.toolCalls.some((call) => call.status === "REJECTED"))) return;
      if (clearComposer) {
        setComposer("");
        setEditTarget(null);
      }
      setAttachment(null);
      setStyleReference(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "发送失败");
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };
  const updateGeneration = async (item: AgentGeneration, action: () => Promise<AgentGeneration>, failure: string) => {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError(null);
    try {
      const updated = await action();
      setDetail((current) => current?.session.id === item.sessionId ? {
        ...current, generations: current.generations.map((generation) => generation.id === item.id ? updated : generation),
      } : current);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : failure);
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };
  const send = () => {
    const text = composer.trim();
    if (!text || !activeId || !activeDetail || !capability?.configured || busy) return;
    if (editTarget) {
      void submitTurn(activeId, () => api.sendGenerationAction(activeId, text, {
        action: "edit", generationId: editTarget,
      }), true);
    } else if (styleReference) {
      if (!attachment) return;
      void submitTurn(activeId, () => api.sendWithStyleReference(activeId, text, attachment, styleReference), true);
    } else {
      void submitTurn(activeId, () => api.sendMessage(activeId, text, attachment ?? undefined), true);
    }
  };
  const continueGeneration = (item: AgentGeneration) => {
    if (busy) return;
    setAttachment(null);
    setStyleReference(null);
    setEditTarget(item.id);
    setComposer(continuePrefix);
  };
  const retryGeneration = (item: AgentGeneration) => {
    if (busy || !capability?.configured || item.sessionId !== activeId) return;
    void submitTurn(item.sessionId, () => api.sendGenerationAction(item.sessionId, "请重试这次失败的任务", {
      action: "retry", generationId: item.id,
    }), false);
  };
  const makeLocalWhite = () => {
    if (!activeId || attachment?.type !== "image/png" || busy) return;
    void submitTurn(activeId, () => api.sendLocalWhiteBackground(activeId, attachment), false);
  };
  const chooseAttachment = (file: File | null) => {
    if (file && file.size > (capability?.maxUploadBytes ?? 30 * 1024 * 1024)) {
      setAttachment(null);
      setError("图片不能超过 30MB");
      return;
    }
    if (file) clearEditTarget();
    setError(null);
    setAttachment(file);
  };
  const chooseStyleReference = (file: File | null) => {
    if (file && file.size > (capability?.maxUploadBytes ?? 30 * 1024 * 1024)) {
      setStyleReference(null);
      setError("风格参考图不能超过 30MB");
      return;
    }
    if (file) clearEditTarget();
    setError(null);
    setStyleReference(file);
  };
  return <main className="agent-shell">
    <ConversationSidebar sessions={sessions} activeId={activeId} onCreate={() => void createNew()}
      onSelect={(id) => { clearEditTarget(); void selectSession(id); }} />
    <section className="agent-main">
      <header className="agent-topbar"><div><h1>商品生图智能体</h1><p>自然语言规划 · Seedream 单并发生成</p></div>
        <div className="agent-topbar-actions"><Link className="agent-designkit-entry" href="/designkit">美图商品套图</Link>
          {capability?.configured ? <span className="configured"><CircleCheck size={15} />已配置 · {capability.imageModel}</span> : <span className="unconfigured">尚未配置火山方舟</span>}
        </div>
      </header>
      {!activeDetail && !error ? <div className="agent-loading"><LoaderCircle className="spin" />正在恢复对话…</div> : null}
      {polling.issue ? <div className="agent-loading" role="alert">
        <span>{polling.issue.kind === "timeout" ? "自动查询已达到 10 分钟上限。" : "暂时无法更新生图进度。"}</span>
        <button type="button" onClick={polling.refresh}>查询任务状态</button>
      </div> : null}
      {activeDetail ? <MessageList messages={activeDetail.messages} toolCalls={activeDetail.toolCalls} generations={activeDetail.generations} mediaUrl={api.agentMediaUrl}
        onContinue={continueGeneration} onRetry={retryGeneration}
        onRetryQuality={(item) => void updateGeneration(item, () => api.retryGenerationQuality(item.id), "无法重试质检")}
        onAdopt={(item, adopted) => void updateGeneration(item, () => api.adoptGeneration(item.id, adopted), "无法保存采用决定")}
        busy={busy} /> : null}
      <AgentComposer value={composer} onChange={setComposer} attachment={attachment} onAttachment={chooseAttachment}
        styleReference={styleReference} onStyleReference={chooseStyleReference} error={error} ready={Boolean(activeDetail)}
        disabled={!capability?.configured || !activeDetail} busy={busy} onSend={send}
        onLocalWhite={activeDetail ? makeLocalWhite : undefined} onClearGenerationTarget={editTarget ? clearEditTarget : undefined}
        onPreviewLayout={api.previewPromotionLayout} />
    </section>
  </main>;
}
