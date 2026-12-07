export type StatAccent = "cyan" | "green" | "yellow" | "crimson" | "neutral";

export interface StatReadoutProps {
  label: string;
  value: number | string;
  tag?: string;
  accent?: StatAccent;
  active?: boolean;
  onClick?: () => void;
  ariaLabel?: string;
}

const ACCENT_BAR: Record<StatAccent, string> = {
  cyan: "bg-[#00f0ff]",
  green: "bg-[#00ff9f]",
  yellow: "bg-[#fcee0a]",
  crimson: "bg-[#ff003c]",
  neutral: "bg-[#8b949e]",
};

const ACCENT_VALUE: Record<StatAccent, string> = {
  cyan: "text-[#e6edf3]",
  green: "text-[#66ffc2]",
  yellow: "text-[#fdf35c]",
  crimson: "text-[#ff6b8d]",
  neutral: "text-[#c9d1d9]",
};

export function StatReadout({
  label,
  value,
  tag,
  accent = "cyan",
  active = false,
  onClick,
  ariaLabel,
}: StatReadoutProps) {
  const frameClass = active
    ? "bg-[#00f0ff]/85 filter-[drop-shadow(0_0_10px_rgba(0,240,255,0.2))]"
    : "bg-white/12 hover:bg-[#00f0ff]/45";

  const content = (
    <div
      className={`cyber-chamfer-sm relative w-full h-full px-3.5 py-3 text-left transition-mech ${
        active
          ? "bg-[#111926]"
          : "bg-[#0d1017] hover:bg-[#141923]"
      }`}
    >
      <div
        className={`absolute left-0 top-2.5 bottom-2.5 w-[2px] ${ACCENT_BAR[accent]} ${
          active ? "opacity-100" : "opacity-60"
        }`}
        aria-hidden="true"
      />
      <div className="flex items-center justify-between gap-1 pl-1.5">
        <span className="text-[10px] font-mono uppercase tracking-widest text-[#8b949e] truncate">
          {label}
        </span>
        {tag && (
          <span className="text-[9px] font-mono text-[#8b949e]/70 shrink-0">
            {tag}
          </span>
        )}
      </div>
      <div
        className={`mt-1.5 pl-1.5 text-2xl font-bold font-mono tabular-nums tracking-tight ${
          active ? "text-[#00f0ff]" : ACCENT_VALUE[accent]
        }`}
      >
        {value}
      </div>
    </div>
  );

  if (!onClick) {
    return (
      <div className={`p-px cyber-chamfer-sm ${frameClass}`}>{content}</div>
    );
  }

  return (
    <div className={`p-px cyber-chamfer-sm transition-mech ${frameClass}`}>
      <button
        type="button"
        onClick={onClick}
        aria-pressed={active}
        aria-label={ariaLabel ?? `Filter by ${label}: ${value}`}
        className="w-full h-full block cyber-chamfer-sm cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#00f0ff]"
      >
        {content}
      </button>
    </div>
  );
}
