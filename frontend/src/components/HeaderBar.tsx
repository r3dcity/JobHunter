import { Cpu, Eye, Radio, ShieldCheck, Sliders } from "lucide-react";
import type { EngineStatusSnapshot } from "../types/jobhunter";
import type { StreamConnection } from "../hooks/useJobHunterStream";
import { CyberPanel, HudBadge } from "./ui";

interface HeaderBarProps {
  connection: StreamConnection;
  status: EngineStatusSnapshot | null;
}

export function HeaderBar({ connection, status }: HeaderBarProps) {
  const isConnected = connection === "connected";

  return (
    <CyberPanel
      as="header"
      reticles={false}
      innerClassName="px-5 py-4 flex flex-col gap-3.5 md:flex-row md:items-center md:justify-between"
    >
      <div className="flex items-center gap-3.5 min-w-0">
        <div
          className="h-11 w-11 shrink-0 p-px cyber-chamfer-sm bg-[#00f0ff]/60"
          aria-hidden="true"
        >
          <div className="h-full w-full cyber-chamfer-sm bg-[#07080d] flex items-center justify-center">
            <Cpu className="h-5 w-5 text-[#00f0ff]" />
          </div>
        </div>

        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="font-display-hud text-xl font-bold uppercase text-[#e6edf3] cyber-glitch-hover cursor-default select-none">
              JOBHUNTER <span className="text-[#00f0ff]">//</span> OS
            </h1>
            <HudBadge tone="cyan" icon={<Eye className="h-3 w-3" />}>
              READ-ONLY
            </HudBadge>
          </div>
          <p className="mt-0.5 text-xs text-[#8b949e] font-sans truncate">
            LinkedIn &amp; External ATS Autonomous Application Telemetry
          </p>
        </div>
      </div>

      <div
        className="flex flex-wrap items-center gap-2"
        aria-label="System telemetry status"
      >
        <HudBadge
          tone={isConnected ? "green" : "yellow"}
          dot
          pulse={isConnected}
          icon={<Radio className="h-3 w-3" />}
        >
          {isConnected ? "SSE LINK ONLINE" : "RECONNECTING..."}
        </HudBadge>

        {status && (
          <>
            <HudBadge
              tone={status.dry_run ? "yellow" : "green"}
              icon={<ShieldCheck className="h-3 w-3" />}
            >
              {status.dry_run ? "MODE: DRY RUN" : "MODE: LIVE"}
            </HudBadge>

            <HudBadge
              tone={status.adapt_cv ? "cyan" : "neutral"}
              icon={<Sliders className="h-3 w-3" />}
            >
              {status.adapt_cv ? "CV TAILOR: ON" : "CV TAILOR: MASTER"}
            </HudBadge>
          </>
        )}
      </div>
    </CyberPanel>
  );
}
