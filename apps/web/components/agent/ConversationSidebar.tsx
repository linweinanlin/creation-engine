import { BookOpen, Box, MessageSquare, Plus } from "lucide-react";
import Link from "next/link";
import type { AgentSession } from "@creation-engine/contracts";

export function ConversationSidebar({ sessions, activeId, onCreate, onSelect }: { sessions: AgentSession[]; activeId: string | null; onCreate: () => void; onSelect: (id: string) => void }) {
  return <aside className="agent-sidebar" aria-label="对话列表">
    <div className="agent-brand"><span><Box size={21} /></span><strong>造物引擎</strong></div>
    <button className="agent-new" type="button" onClick={onCreate}><Plus size={17} />新建对话</button>
    <h2>最近对话</h2>
    <nav className="agent-sessions">{sessions.map((item) => <button type="button" className={item.id === activeId ? "active" : ""} key={item.id} onClick={() => onSelect(item.id)} aria-label={item.title}><MessageSquare size={16} /><span><strong>{item.title}</strong><small>{new Date(item.updatedAt).toLocaleDateString("zh-CN")}</small></span></button>)}</nav>
    <Link className="agent-learning-link" href="/learning"><BookOpen size={17} />学习中心</Link>
  </aside>;
}
