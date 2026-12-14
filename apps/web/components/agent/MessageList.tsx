import { Bot, UserRound } from "lucide-react";
import { Fragment, useEffect, useRef } from "react";
import type { AgentGeneration, AgentMessage, AgentToolCall } from "@creation-engine/contracts";
import { GenerationCard } from "./GenerationCard";

export function MessageList({ messages, toolCalls, generations, mediaUrl, onContinue, onRetry, onRetryQuality, onAdopt, busy }: {
  messages: AgentMessage[]; toolCalls: AgentToolCall[]; generations: AgentGeneration[];
  mediaUrl: (name: string) => string; onContinue: (item: AgentGeneration) => void; onRetry: (item: AgentGeneration) => void;
  onRetryQuality?: (item: AgentGeneration) => void;
  onAdopt?: (item: AgentGeneration, adopted: boolean) => void;
  busy?: boolean;
}) {
  const list = useRef<HTMLDivElement>(null);
  const previous = useRef<{ message?: string; results: Set<string> } | null>(null);
  const latestMessageId = messages.at(-1)?.id;
  const completedIds = generations
    .filter((item) => item.status === "COMPLETED" || item.status === "FAILED")
    .map((item) => item.id).join(",");
  useEffect(() => {
    const element = list.current;
    const results = new Set(completedIds ? completedIds.split(",") : []);
    const last = previous.current;
    previous.current = { message: latestMessageId, results };
    if (!element) return;
    if (last && last.message === latestMessageId) {
      const arrived = [...results].findLast((id) => !last.results.has(id));
      if (!arrived) return;
      const card = [...element.querySelectorAll<HTMLElement>("[data-generation-result]")]
        .find((item) => item.dataset.generationResult === arrived);
      if (card?.scrollIntoView) {
        card.scrollIntoView({ block: "nearest" });
        return;
      }
    }
    element.scrollTop = element.scrollHeight;
  }, [completedIds, latestMessageId]);

  const callMessages = new Map(toolCalls.map((call) => [call.id, call.messageId]));
  const turnEnd = new Map<string, string>();
  let userMessageId: string | undefined;
  for (const item of messages) {
    if (item.role === "USER") userMessageId = item.id;
    if (userMessageId) turnEnd.set(userMessageId, item.id);
  }
  const byTurnEnd = new Map<string, AgentGeneration[]>();
  const unlinked: AgentGeneration[] = [];
  for (const item of generations) {
    const messageId = callMessages.get(item.toolCallId);
    const anchor = messageId ? turnEnd.get(messageId) : undefined;
    if (!anchor) {
      unlinked.push(item);
      continue;
    }
    const group = byTurnEnd.get(anchor) ?? [];
    group.push(item);
    byTurnEnd.set(anchor, group);
  }
  const renderGeneration = (item: AgentGeneration) => <div key={item.id} data-generation-result={item.id}>
    <GenerationCard generation={item} mediaUrl={mediaUrl} onContinue={onContinue} onRetry={() => onRetry(item)}
      onRetryQuality={onRetryQuality} onAdopt={onAdopt} busy={busy} />
  </div>;

  return <div ref={list} className="agent-message-list" aria-live="polite">
    {messages.length === 0 ? <div className="agent-empty"><Bot size={28} /><h2>从一张商品图开始</h2><p>上传商品图，用自然语言描述场景、构图或修改目标。</p></div> : messages.map((item) => <Fragment key={item.id}>
      <article className={`agent-message ${item.role.toLowerCase()}`}><span>{item.role === "USER" ? <UserRound size={17} /> : <Bot size={17} />}</span><div><strong>{item.role === "USER" ? "我" : "造物引擎"}</strong><p>{item.content}</p></div></article>
      {byTurnEnd.get(item.id)?.map(renderGeneration)}
    </Fragment>)}
    {unlinked.map(renderGeneration)}
  </div>;
}
