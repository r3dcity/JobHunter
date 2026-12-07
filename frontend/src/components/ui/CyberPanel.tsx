import type { ReactNode } from "react";

export interface CyberPanelProps {
  title?: string;
  tag?: string;
  icon?: ReactNode;
  headerRight?: ReactNode;
  active?: boolean;
  reticles?: boolean;
  as?: "section" | "aside" | "header" | "div";
  children: ReactNode;
  className?: string;
  innerClassName?: string;
  ariaLabel?: string;
}

export function CyberPanel({
  title,
  tag,
  icon,
  headerRight,
  active = false,
  reticles = true,
  as = "section",
  children,
  className = "",
  innerClassName = "p-5",
  ariaLabel,
}: CyberPanelProps) {
  const Tag = as;

  return (
    <Tag
      aria-label={ariaLabel}
      className={`cyber-frame cyber-chamfer ${
        active ? "cyber-frame-active" : ""
      } ${className}`}
    >
      <div
        className={`cyber-frame-inner cyber-chamfer relative h-full ${
          reticles ? "cyber-reticle" : ""
        } ${innerClassName}`}
      >
        {(title || tag || headerRight) && (
          <header className="flex items-center justify-between gap-3 border-b border-[#00f0ff]/18 pb-2.5 mb-3.5">
            <div className="flex items-center gap-2 min-w-0">
              {icon && (
                <span className="shrink-0 text-[#00f0ff]" aria-hidden="true">
                  {icon}
                </span>
              )}
              {title && (
                <h2 className="font-display-hud text-xs font-semibold uppercase text-[#e6edf3] truncate">
                  {title}
                </h2>
              )}
              {tag && (
                <span className="shrink-0 font-mono text-[10px] tracking-wider text-[#8b949e]">
                  [{tag}]
                </span>
              )}
            </div>
            {headerRight && <div className="shrink-0">{headerRight}</div>}
          </header>
        )}
        {children}
      </div>
    </Tag>
  );
}
