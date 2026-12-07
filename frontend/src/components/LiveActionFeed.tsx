import { useMemo } from "react";
import { Terminal } from "lucide-react";
import type { LiveActionEvent } from "../types/jobhunter";
import { CyberPanel, TerminalLog } from "./ui";
import type { TerminalLogEntry } from "./ui";

interface LiveActionFeedProps {
  actions: LiveActionEvent[];
}

function formatTime(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "--:--:--";
  return dt.toLocaleTimeString([], { hour12: false });
}

export function LiveActionFeed({ actions }: LiveActionFeedProps) {
  const entries = useMemo<TerminalLogEntry[]>(
    () =>
      actions.map((ev) => ({
        id: ev.id,
        timestamp: formatTime(ev.timestamp),
        level: ev.level,
        tag: ev.phase,
        message: ev.message,
        meta:
          ev.company || ev.role_title
            ? `${ev.company}${ev.role_title ? ` · ${ev.role_title}` : ""}`
            : undefined,
      })),
    [actions]
  );

  return (
    <CyberPanel
      as="aside"
      title="Live Action Stream"
      tag="LOG-05"
      icon={<Terminal className="h-4 w-4" />}
      headerRight={
        <span className="font-mono text-[11px] tabular-nums text-[#8b949e]">
          {actions.length} events
        </span>
      }
      className="h-[580px]"
      innerClassName="p-4 flex flex-col h-full"
    >
      <TerminalLog
        entries={entries}
        emptyMessage="Waiting for live engine events..."
      />
    </CyberPanel>
  );
}
