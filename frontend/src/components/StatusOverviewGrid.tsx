import { Activity, Clock, Mail, Terminal, Zap, AlertTriangle } from "lucide-react";
import type { EnginePhase, EngineStatusSnapshot } from "../types/jobhunter";
import { useCountdown } from "../hooks/useCountdown";

interface StatusOverviewGridProps {
  status: EngineStatusSnapshot | null;
}

const PHASE_META: Record<EnginePhase, { label: string; badgeClass: string }> = {
  idle: {
    label: "STANDBY",
    badgeClass: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  },
  starting: {
    label: "INITIALIZING",
    badgeClass: "border-[#00ff88]/60 bg-[#00ff88]/15 text-[#00ff88]",
  },
  syncing_cv: {
    label: "SYNCING CV",
    badgeClass: "border-cyan-400/50 bg-cyan-400/10 text-cyan-300",
  },
  searching: {
    label: "SCANNING LINKEDIN",
    badgeClass: "border-[#00ff88]/60 bg-[#00ff88]/15 text-[#00ff88]",
  },
  filtering: {
    label: "FILTERING",
    badgeClass: "border-teal-400/50 bg-teal-400/10 text-teal-300",
  },
  tailoring_cv: {
    label: "TAILORING CV",
    badgeClass: "border-lime-400/50 bg-lime-400/10 text-lime-300",
  },
  applying: {
    label: "APPLYING",
    badgeClass: "border-[#00ff88] bg-[#00ff88]/20 text-[#00ff88] shadow-[0_0_12px_rgba(0,255,136,0.35)]",
  },
  cooling_down: {
    label: "COOLDOWN",
    badgeClass: "border-amber-400/60 bg-amber-400/10 text-amber-300",
  },
  polling_gmail: {
    label: "GMAIL SYNC",
    badgeClass: "border-cyan-400/50 bg-cyan-400/10 text-cyan-300",
  },
  cap_reached: {
    label: "DAILY CAP REACHED",
    badgeClass: "border-amber-500/60 bg-amber-500/15 text-amber-300",
  },
  error: {
    label: "ERROR",
    badgeClass: "border-rose-500/60 bg-rose-500/15 text-rose-300",
  },
};

export function StatusOverviewGrid({ status }: StatusOverviewGridProps) {
  const phase = status?.phase ?? "idle";
  const phaseMeta = PHASE_META[phase] ?? PHASE_META.idle;
  const dailyCap = status?.daily_cap ?? 15;
  const appliedToday = status?.applied_today ?? 0;
  const quotaPct = Math.min(100, Math.round((appliedToday / Math.max(dailyCap, 1)) * 100));

  const mainCountdown = useCountdown(
    status?.countdown.target_at ?? null,
    status?.countdown.total_seconds ?? 0
  );
  const gmailCountdown = useCountdown(status?.next_gmail_poll_at ?? null, 300);

  return (
    <section className="grid grid-cols-1 gap-4 lg:grid-cols-3">
      {/* 1. Engine Status & Daily Quota */}
      <div
        className={`cyber-card rounded-xl p-5 flex flex-col justify-between gap-4 ${
          status?.is_running ? "cyber-card-active" : ""
        }`}
      >
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs font-mono uppercase tracking-widest text-[#7cc9a0]">
            <Activity className="h-4 w-4 text-[#00ff88]" />
            Engine Status
          </div>
          <span
            className={`inline-flex items-center gap-1.5 rounded border px-2.5 py-0.5 text-[11px] font-mono font-semibold tracking-wider ${phaseMeta.badgeClass}`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full bg-current ${
                status?.is_running ? "animate-ping" : ""
              }`}
            />
            {phaseMeta.label}
          </span>
        </div>

        <div className="space-y-3">
          <div>
            <div className="flex items-baseline justify-between text-xs font-mono mb-1.5">
              <span className="text-[#7cc9a0]">DAILY APPLICATION QUOTA</span>
              <span className="text-[#00ff88] font-bold">
                {appliedToday} / {dailyCap}
              </span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-[#02120b] border border-[#00ff88]/20">
              <div
                className="h-full bg-gradient-to-r from-emerald-500 to-[#00ff88] transition-all duration-500 shadow-[0_0_10px_rgba(0,255,136,0.6)]"
                style={{ width: `${quotaPct}%` }}
              />
            </div>
          </div>

          <div className="flex items-center justify-between text-xs font-mono border-t border-[#00ff88]/15 pt-2.5">
            <span className="text-[#7cc9a0]">ACTIVE PROFILE</span>
            <span className="text-[#d6ffe9] truncate max-w-[60%]">
              {status?.current_profile || "All enabled profiles"}
            </span>
          </div>
        </div>
      </div>

      {/* 2. Live Action Spotlight */}
      <div
        className={`cyber-card rounded-xl p-5 flex flex-col justify-between gap-3 ${
          status?.is_running ? "cyber-card-active" : ""
        }`}
      >
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs font-mono uppercase tracking-widest text-[#7cc9a0]">
            <Terminal className="h-4 w-4 text-[#00ff88]" />
            Live Action
          </div>
          {status?.is_running && (
            <span className="inline-flex items-center gap-1 text-[11px] font-mono text-[#00ff88]">
              <Zap className="h-3.5 w-3.5 animate-pulse" />
              EXECUTING
            </span>
          )}
        </div>

        <div className="rounded-lg border border-[#00ff88]/20 bg-[#020b07] px-3.5 py-2.5 font-mono text-sm text-[#d6ffe9] min-h-[3.25rem] flex items-center">
          <span className="text-[#00ff88] mr-2">&gt;</span>
          <span className="line-clamp-2">
            {status?.current_action || "Waiting for next scheduled cycle..."}
          </span>
        </div>

        {status?.current_job ? (
          <div className="flex items-center justify-between gap-2 rounded-lg border border-emerald-500/25 bg-emerald-950/30 px-3 py-2 text-xs font-mono">
            <div className="min-w-0">
              <div className="font-semibold text-[#e6fff2] truncate">
                {status.current_job.company} — {status.current_job.role_title}
              </div>
              <div className="text-[#7cc9a0] truncate">
                {status.current_job.platform}
                {status.current_job.location ? ` · ${status.current_job.location}` : ""}
              </div>
            </div>
            {status.current_job.fit_score > 0 && (
              <span className="shrink-0 rounded border border-[#00ff88]/40 bg-[#00ff88]/10 px-2 py-0.5 text-[#00ff88] font-bold">
                {status.current_job.fit_score}% FIT
              </span>
            )}
          </div>
        ) : status?.last_error ? (
          <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-xs font-mono text-rose-300">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span className="truncate">{status.last_error}</span>
          </div>
        ) : (
          <div className="text-xs font-mono text-[#5ba37d]">
            No active job target locked.
          </div>
        )}
      </div>

      {/* 3. Countdown Timer */}
      <div className="cyber-card rounded-xl p-5 flex flex-col justify-between gap-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs font-mono uppercase tracking-widest text-[#7cc9a0]">
            <Clock className="h-4 w-4 text-[#00ff88]" />
            Countdown Timer
          </div>
          <span className="text-[11px] font-mono uppercase text-[#7cc9a0]">
            {status?.countdown.kind === "cooldown"
              ? "RATE LIMITER"
              : status?.countdown.kind === "next_apply_cycle"
              ? "NEXT CYCLE"
              : "STANDBY"}
          </span>
        </div>

        <div className="flex items-baseline justify-between gap-3">
          <div className="text-4xl font-bold font-mono tabular-nums tracking-wider text-[#00ff88] cyber-glow-text">
            {mainCountdown.isActive ? mainCountdown.formatted : "00:00"}
          </div>
          <div className="text-right text-xs font-mono text-[#9be8be]">
            {status?.countdown.label || "No active timer"}
          </div>
        </div>

        <div className="space-y-2">
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-[#02120b] border border-[#00ff88]/20">
            <div
              className="h-full bg-[#00ff88] transition-all duration-300"
              style={{
                width: `${mainCountdown.isActive ? mainCountdown.progressPercent : 0}%`,
              }}
            />
          </div>
          <div className="flex items-center justify-between text-[11px] font-mono text-[#7cc9a0]">
            <span className="inline-flex items-center gap-1.5">
              <Mail className="h-3.5 w-3.5 text-emerald-400" />
              Next Gmail Poll
            </span>
            <span className="tabular-nums text-[#d6ffe9]">
              {gmailCountdown.isActive ? gmailCountdown.formatted : "--:--"}
            </span>
          </div>
        </div>
      </div>
    </section>
  );
}
