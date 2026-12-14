import { useEffect, useEffectEvent, useRef, useState } from "react";

export const POLLING_WINDOW_MS = 10 * 60_000;

type PollIssue = { kind: "timeout" } | { kind: "error"; reason: unknown };

interface PollingOptions {
  scope: string | null;
  enabled?: boolean;
  intervalMs: number;
  initialDelayMs?: number;
  deadlineAt?: number;
  poll: (isCurrent: () => boolean) => Promise<void>;
}

export function usePolling({ scope, enabled = true, intervalMs, initialDelayMs = intervalMs, deadlineAt, poll }: PollingOptions) {
  const [feedback, setFeedback] = useState<{ scope: string; issue: PollIssue } | null>(null);
  const refreshAction = useRef<(() => void) | null>(null);
  const runningScopes = useRef(new Set<string>());
  const pollLatest = useEffectEvent(poll);

  useEffect(() => {
    if (!scope) return;
    const currentScope = scope;
    const running = runningScopes.current;
    const deadline = deadlineAt ?? (Date.now() + POLLING_WINDOW_MS);
    let disposed = false;
    let timer: number | undefined;
    let timeout: number | undefined;

    function schedule(delay: number) {
      window.clearTimeout(timer);
      if (!disposed && enabled && document.visibilityState !== "hidden" && Date.now() + delay < deadline) {
        timer = window.setTimeout(() => void run(), delay);
      }
    }

    async function run(manual = false) {
      if (disposed || document.visibilityState === "hidden" || (!manual && Date.now() >= deadline)) return;
      if (running.has(currentScope)) {
        schedule(intervalMs);
        return;
      }
      window.clearTimeout(timer);
      running.add(currentScope);
      try {
        await pollLatest(() => !disposed);
        if (!disposed) {
          setFeedback(enabled && Date.now() >= deadline ? { scope: currentScope, issue: { kind: "timeout" } } : null);
        }
      } catch (reason) {
        if (!disposed) setFeedback({ scope: currentScope, issue: { kind: "error", reason } });
      } finally {
        running.delete(currentScope);
        schedule(intervalMs);
      }
    }

    function onVisibilityChange() {
      if (document.visibilityState === "hidden") window.clearTimeout(timer);
      else if (!running.has(currentScope)) schedule(0);
    }

    refreshAction.current = () => void run(true);
    if (enabled) {
      timeout = window.setTimeout(() => setFeedback({ scope: currentScope, issue: { kind: "timeout" } }), Math.max(0, deadline - Date.now()));
      document.addEventListener("visibilitychange", onVisibilityChange);
      schedule(initialDelayMs);
    }

    return () => {
      disposed = true;
      refreshAction.current = null;
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.clearTimeout(timer);
      window.clearTimeout(timeout);
    };
  }, [scope, enabled, intervalMs, initialDelayMs, deadlineAt]);

  return {
    issue: feedback?.scope === scope ? feedback.issue : null,
    refresh: () => refreshAction.current?.(),
  };
}
