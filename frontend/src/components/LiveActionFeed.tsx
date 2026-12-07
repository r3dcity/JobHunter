import { Terminal } from "lucide-react";
import type { ActionLevel, LiveActionEvent } from "../types/jobhunter";

interface LiveActionFeedProps {
  actions: LiveActionEvent[];
}

const LEVEL_STYLES: Record<ActionLevel, string> = {
  info: "text-[#9be8be] border-[#00ff88]/30 bg-[#00ff88]/5",
  success: "text-[#00ff88] border-[#00ff88]/60 bg-[#00ff88]/10",
  warning: "text-amber-300 border-amber-400/50 bg-amber-400/10",
  error: "text-rose-300 border-rose-500/50 bg-rose-500/10",
};

function formatTime(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "--:--:--";
  return dt.toLocaleTimeString([], { hour12: false });
}

export function LiveActionFeed({ actions }: LiveActionFeedProps) {
  return (
    <aside className="cyber-card rounded-xl p-4 flex flex-col h-[560px]">
      <div className="flex items-center justify-between border-b border-[#00ff88]/20 pb-3 mb-3">
        <div className="flex items-center gap-2 text-xs font-mono uppercase tracking-widest text-[#7cc9a0]">
          <Terminal className="h-4 w-4 text-[#00ff88]" />
          Live Action Stream
        </div>
        <span className="text-[11px] font-mono text-[#5ba37d]">
          {actions.length} events
        </span>
      </div>

      <div className="flex-1 overflow-y-auto space-y-2 pr-1 font-mono text-xs">
        {actions.length === 0 ? (
          <div className="h-full flex items-center justify-center text-center text-[#5ba37d] px-4">
            Waiting for live engine events...
          </div>
        ) : (
          actions.map((ev) => (
            <div
              key={ev.id}
              className={`rounded-lg border px-3 py-2 transition-colors ${LEVEL_STYLES[ev.level]}`}
            >
              <div className="flex items-center justify-between gap-2 text-[10px] opacity-80 mb-1">
                <span className="uppercase tracking-wider">[{ev.phase}]</span>
                <span className="tabular-nums">{formatTime(ev.timestamp)}</span>
              </div>
              <div className="leading-relaxed break-words">{ev.message}</div>
              {(ev.company || ev.role_title) && (
                <div className="mt-1 text-[11px] text-[#7cc9a0] truncate">
                  {ev.company}
                  {ev.role_title ? ` · ${ev.role_title}` : ""}
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </aside>
  );
}
