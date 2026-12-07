import {
  Activity,
  AlertTriangle,
  Clock,
  Mail,
  Terminal,
  Zap,
} from "lucide-react";
import type { EnginePhase, EngineStatusSnapshot } from "../types/jobhunter";
import { useCountdown } from "../hooks/useCountdown";
import { CyberPanel, HudBadge } from "./ui";
import type { HudBadgeTone } from "./ui";

interface StatusOverviewGridProps {
  status: EngineStatusSnapshot | null;
}

const PHASE_META: Record<EnginePhase, { label: string; tone: HudBadgeTone }> = {
  idle: { label: "STANDBY", tone: "neutral" },
  starting: { label: "INITIALIZING", tone: "cyan" },
  syncing_cv: { label: "SYNCING CV", tone: "cyan" },
  searching: { label: "SCANNING LINKEDIN", tone: "cyan" },
  filtering: { label: "FILTERING", tone: "cyan" },
  tailoring_cv: { label: "TAILORING CV", tone: "yellow" },
  applying: { label: "APPLYING", tone: "green" },
  cooling_down: { label: "COOLDOWN", tone: "yellow" },
  polling_gmail: { label: "GMAIL SYNC", tone: "cyan" },
  cap_reached: { label: "DAILY CAP REACHED", tone: "yellow" },
  error: { label: "ERROR", tone: "crimson" },
};

export function StatusOverviewGrid({ status }: StatusOverviewGridProps) {
  const phase = status?.phase ?? "idle";
  const phaseMeta = PHASE_META[phase] ?? PHASE_META.idle;
  const dailyCap = status?.daily_cap ?? 15;
  const appliedToday = status?.applied_today ?? 0;
  const quotaPct = Math.min(
    100,
    Math.round((appliedToday / Math.max(dailyCap, 1)) * 100)
  );

  const mainCountdown = useCountdown(
    status?.countdown.target_at ?? null,
    status?.countdown.total_seconds ?? 0
  );
  const gmailCountdown = useCountdown(status?.next_gmail_poll_at ?? null, 300);

  return (
    <section
      aria-label="Engine telemetry overview"
      className="grid grid-cols-1 gap-4 lg:grid-cols-3"
    >
      {/* 1. Engine Status & Daily Quota */}
      <CyberPanel
        title="Engine Status"
        tag="SYS-01"
        icon={<Activity className="h-4 w-4" />}
        active={Boolean(status?.is_running)}
        headerRight={
          <HudBadge
            tone={phaseMeta.tone}
            dot
            pulse={Boolean(status?.is_running)}
          >
            {phaseMeta.label}
          </HudBadge>
        }
        innerClassName="p-5 flex flex-col justify-between gap-4"
      >
        <div className="space-y-3.5">
          <div>
            <div className="flex items-baseline justify-between text-[11px] font-mono mb-2">
              <span className="uppercase tracking-wider text-[#8b949e]">
                Daily Application Quota
              </span>
              <span className="tabular-nums font-semibold text-[#e6edf3]">
                <span className="text-[#00f0ff]">{appliedToday}</span>
                <span className="text-[#8b949e] mx-1">/</span>
                {dailyCap}
              </span>
            </div>
            <div
              className="h-2 w-full overflow-hidden bg-[#07080d] border border-[#00f0ff]/20 cyber-chamfer-xs"
              role="progressbar"
              aria-valuenow={appliedToday}
              aria-valuemin={0}
              aria-valuemax={dailyCap}
              aria-label="Daily application quota"
            >
              <div
                className="h-full bg-gradient-to-r from-[#00f0ff] to-[#00ff9f] transition-[width] duration-300 ease-out"
                style={{ width: `${quotaPct}%` }}
              />
            </div>
          </div>

          <div className="flex items-center justify-between gap-3 text-xs font-mono border-t border-white/8 pt-3">
            <span className="text-[11px] uppercase tracking-wider text-[#8b949e]">
              Active Profile
            </span>
            <span className="text-[#e6edf3] truncate max-w-[62%]">
              {status?.current_profile || "All enabled profiles"}
            </span>
          </div>
        </div>
      </CyberPanel>

      {/* 2. Live Action Spotlight */}
      <CyberPanel
        title="Live Action"
        tag="EXEC-02"
        icon={<Terminal className="h-4 w-4" />}
        active={Boolean(status?.is_running)}
        headerRight={
          status?.is_running ? (
            <HudBadge tone="cyan" icon={<Zap className="h-3 w-3 animate-pulse" />}>
              EXECUTING
            </HudBadge>
          ) : (
            <span className="font-mono text-[10px] uppercase tracking-widest text-[#8b949e]">
              IDLE
            </span>
          )
        }
        innerClassName="p-5 flex flex-col justify-between gap-3"
      >
        <div className="border border-[#00f0ff]/20 bg-[#07080d] px-3.5 py-2.5 font-mono text-xs text-[#e6edf3] min-h-[3.25rem] flex items-center cyber-chamfer-xs">
          <span className="text-[#00f0ff] mr-2 select-none" aria-hidden="true">
            &gt;
          </span>
          <span className="line-clamp-2 leading-relaxed">
            {status?.current_action || "Waiting for next scheduled cycle..."}
          </span>
        </div>

        {status?.current_job ? (
          <div className="flex items-center justify-between gap-2.5 border border-[#00f0ff]/22 bg-[#141923]/80 px-3 py-2 text-xs cyber-chamfer-xs">
            <div className="min-w-0">
              <div className="font-semibold text-[#e6edf3] truncate">
                {status.current_job.company} — {status.current_job.role_title}
              </div>
              <div className="text-[11px] font-mono text-[#8b949e] truncate">
                {status.current_job.platform}
                {status.current_job.location
                  ? ` · ${status.current_job.location}`
                  : ""}
              </div>
            </div>
            {status.current_job.fit_score > 0 && (
              <HudBadge tone="green">
                {status.current_job.fit_score}% FIT
              </HudBadge>
            )}
          </div>
        ) : status?.last_error ? (
          <div
            role="alert"
            className="flex items-center gap-2 border border-[#ff003c]/45 bg-[#ff003c]/10 px-3 py-2 text-xs font-mono text-[#ff6b8d] cyber-chamfer-xs"
          >
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="truncate">{status.last_error}</span>
          </div>
        ) : (
          <div className="text-xs font-mono text-[#8b949e]">
            No active job target locked.
          </div>
        )}
      </CyberPanel>

      {/* 3. Countdown Timer */}
      <CyberPanel
        title="Countdown Timer"
        tag="CLK-03"
        icon={<Clock className="h-4 w-4" />}
        headerRight={
          <span className="font-mono text-[10px] uppercase tracking-widest text-[#8b949e]">
            {status?.countdown.kind === "cooldown"
              ? "RATE LIMITER"
              : status?.countdown.kind === "next_apply_cycle"
              ? "NEXT CYCLE"
              : "STANDBY"}
          </span>
        }
        innerClassName="p-5 flex flex-col justify-between gap-3"
      >
        <div className="flex items-baseline justify-between gap-3">
          <div
            className={`text-4xl font-bold font-mono tabular-nums tracking-wider ${
              mainCountdown.isActive ? "text-[#00f0ff]" : "text-[#8b949e]"
            }`}
          >
            {mainCountdown.isActive ? mainCountdown.formatted : "00:00"}
          </div>
          <div className="text-right text-xs font-mono text-[#8b949e] max-w-[48%] truncate">
            {status?.countdown.label || "No active timer"}
          </div>
        </div>

        <div className="space-y-2.5">
          <div
            className="h-1.5 w-full overflow-hidden bg-[#07080d] border border-[#00f0ff]/20 cyber-chamfer-xs"
            role="progressbar"
            aria-valuenow={Math.round(
              mainCountdown.isActive ? mainCountdown.progressPercent : 0
            )}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label="Countdown progress"
          >
            <div
              className="h-full bg-[#00f0ff] transition-[width] duration-300 ease-out"
              style={{
                width: `${
                  mainCountdown.isActive ? mainCountdown.progressPercent : 0
                }%`,
              }}
            />
          </div>
          <div className="flex items-center justify-between text-[11px] font-mono text-[#8b949e] pt-0.5">
            <span className="inline-flex items-center gap-1.5">
              <Mail className="h-3.5 w-3.5 text-[#00f0ff]" aria-hidden="true" />
              Next Gmail Poll
            </span>
            <span className="tabular-nums text-[#e6edf3]">
              {gmailCountdown.isActive ? gmailCountdown.formatted : "--:--"}
            </span>
          </div>
        </div>
      </CyberPanel>
    </section>
  );
}
