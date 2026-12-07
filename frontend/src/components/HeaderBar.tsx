import { Eye, Radio, ShieldCheck, Cpu } from "lucide-react";
import type { EngineStatusSnapshot } from "../types/jobhunter";
import type { StreamConnection } from "../hooks/useJobHunterStream";

interface HeaderBarProps {
  connection: StreamConnection;
  status: EngineStatusSnapshot | null;
}

export function HeaderBar({ connection, status }: HeaderBarProps) {
  const isConnected = connection === "connected";

  return (
    <header className="cyber-card rounded-xl px-5 py-4 flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
      <div className="flex items-center gap-3.5">
        <div className="h-10 w-10 rounded-lg bg-[#00ff88]/10 border border-[#00ff88]/40 flex items-center justify-center shadow-[0_0_16px_rgba(0,255,136,0.25)]">
          <Cpu className="h-5 w-5 text-[#00ff88]" />
        </div>
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-lg font-bold tracking-wider uppercase text-[#e6fff2] cyber-glow-text font-mono">
              JOBHUNTER // OS
            </h1>
            <span className="inline-flex items-center gap-1 rounded border border-[#00ff88]/30 bg-[#00ff88]/10 px-2 py-0.5 text-[10px] font-mono uppercase tracking-widest text-[#00ff88]">
              <Eye className="h-3 w-3" />
              READ-ONLY
            </span>
          </div>
          <p className="text-xs text-[#7cc9a0] font-mono">
            LinkedIn &amp; External ATS Autonomous Application Telemetry
          </p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2.5 font-mono text-xs">
        <span
          className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 ${
            isConnected
              ? "border-[#00ff88]/45 bg-[#00ff88]/10 text-[#00ff88]"
              : "border-amber-400/45 bg-amber-400/10 text-amber-300"
          }`}
        >
          <Radio className={`h-3.5 w-3.5 ${isConnected ? "animate-pulse" : ""}`} />
          {isConnected ? "SSE LINK ONLINE" : "RECONNECTING..."}
        </span>

        {status && (
          <>
            <span
              className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 ${
                status.dry_run
                  ? "border-amber-400/40 bg-amber-500/10 text-amber-300"
                  : "border-[#00ff88]/50 bg-[#00ff88]/15 text-[#00ff88]"
              }`}
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              {status.dry_run ? "MODE: DRY RUN" : "MODE: LIVE"}
            </span>

            <span className="inline-flex items-center rounded-md border border-emerald-500/30 bg-emerald-950/50 px-2.5 py-1 text-emerald-300">
              {status.adapt_cv ? "CV TAILOR: ON" : "CV TAILOR: MASTER"}
            </span>
          </>
        )}
      </div>
    </header>
  );
}
