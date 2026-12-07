export type TerminalLogLevel = "info" | "success" | "warning" | "error";

export interface TerminalLogEntry {
  id: string | number;
  timestamp: string;
  level: TerminalLogLevel;
  tag: string;
  message: string;
  meta?: string;
}

export interface TerminalLogProps {
  entries: TerminalLogEntry[];
  emptyMessage?: string;
  className?: string;
}

const LEVEL_BORDER: Record<TerminalLogLevel, string> = {
  info: "border-l-[#00f0ff]/70 border-white/8 bg-[#07080d]/90",
  success: "border-l-[#00ff9f] border-[#00ff9f]/20 bg-[#00ff9f]/[0.04]",
  warning: "border-l-[#fcee0a] border-[#fcee0a]/25 bg-[#fcee0a]/[0.04]",
  error: "border-l-[#ff003c] border-[#ff003c]/30 bg-[#ff003c]/[0.06]",
};

const LEVEL_TAG: Record<TerminalLogLevel, string> = {
  info: "text-[#00f0ff]",
  success: "text-[#00ff9f]",
  warning: "text-[#fcee0a]",
  error: "text-[#ff6b8d]",
};

export function TerminalLog({
  entries,
  emptyMessage = "Awaiting telemetry stream...",
  className = "",
}: TerminalLogProps) {
  return (
    <div
      role="log"
      aria-live="polite"
      aria-relevant="additions"
      className={`flex-1 overflow-y-auto space-y-2 pr-1 font-mono text-xs ${className}`}
    >
      {entries.length === 0 ? (
        <div className="h-full flex items-center justify-center text-center text-[#8b949e] px-4">
          <span className="text-[#00f0ff] mr-2">&gt;</span>
          {emptyMessage}
        </div>
      ) : (
        entries.map((entry) => (
          <div
            key={entry.id}
            className={`border border-l-2 px-3 py-2 cyber-chamfer-xs ${LEVEL_BORDER[entry.level]}`}
          >
            <div className="flex items-center justify-between gap-2 text-[10px] mb-1">
              <span
                className={`uppercase tracking-widest font-semibold ${LEVEL_TAG[entry.level]}`}
              >
                [{entry.tag}]
              </span>
              <span className="tabular-nums text-[#8b949e]">{entry.timestamp}</span>
            </div>
            <div className="text-[#e6edf3] leading-relaxed break-words font-sans text-xs">
              {entry.message}
            </div>
            {entry.meta && (
              <div className="mt-1 text-[11px] font-mono text-[#8b949e] truncate">
                {entry.meta}
              </div>
            )}
          </div>
        ))
      )}
    </div>
  );
}
