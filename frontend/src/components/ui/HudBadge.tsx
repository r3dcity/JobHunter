import type { ReactNode } from "react";

export type HudBadgeTone = "cyan" | "green" | "yellow" | "crimson" | "neutral";

export interface HudBadgeProps {
  tone?: HudBadgeTone;
  dot?: boolean;
  pulse?: boolean;
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
}

const TONE_STYLES: Record<HudBadgeTone, string> = {
  cyan: "border-[#00f0ff]/45 bg-[#00f0ff]/10 text-[#7df9ff]",
  green: "border-[#00ff9f]/45 bg-[#00ff9f]/10 text-[#66ffc2]",
  yellow: "border-[#fcee0a]/45 bg-[#fcee0a]/10 text-[#fdf35c]",
  crimson: "border-[#ff003c]/50 bg-[#ff003c]/12 text-[#ff6b8d]",
  neutral: "border-white/15 bg-[#141923] text-[#9ea7b3]",
};

const DOT_STYLES: Record<HudBadgeTone, string> = {
  cyan: "bg-[#00f0ff]",
  green: "bg-[#00ff9f]",
  yellow: "bg-[#fcee0a]",
  crimson: "bg-[#ff003c]",
  neutral: "bg-[#8b949e]",
};

export function HudBadge({
  tone = "cyan",
  dot = false,
  pulse = false,
  icon,
  children,
  className = "",
}: HudBadgeProps) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 border px-2 py-0.5 text-[10px] font-mono font-semibold uppercase tracking-widest cyber-chamfer-xs whitespace-nowrap ${TONE_STYLES[tone]} ${className}`}
    >
      {dot && (
        <span className="relative flex h-1.5 w-1.5 shrink-0" aria-hidden="true">
          {pulse && (
            <span
              className={`absolute inline-flex h-full w-full rounded-full opacity-75 animate-ping ${DOT_STYLES[tone]}`}
            />
          )}
          <span
            className={`relative inline-flex h-1.5 w-1.5 rounded-full ${DOT_STYLES[tone]}`}
          />
        </span>
      )}
      {icon && (
        <span className="shrink-0" aria-hidden="true">
          {icon}
        </span>
      )}
      <span>{children}</span>
    </span>
  );
}
