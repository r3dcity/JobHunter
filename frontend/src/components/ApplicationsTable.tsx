import { ExternalLink, FileText, Mail, Search } from "lucide-react";
import type { ApplicationItem } from "../types/jobhunter";

interface ApplicationsTableProps {
  applications: ApplicationItem[];
  searchQuery: string;
  onSearchChange: (value: string) => void;
  statusFilter: string;
  onStatusFilterChange: (value: string) => void;
  recentlyUpdatedIds: Set<string>;
  onSelectApplication: (app: ApplicationItem) => void;
}

const STATUS_BADGE: Record<string, string> = {
  Applied: "border-[#00ff88]/60 bg-[#00ff88]/15 text-[#00ff88]",
  "Applied (Confirmed)": "border-[#00ff88] bg-[#00ff88]/20 text-[#00ff88]",
  "Dry Run Ready": "border-cyan-400/50 bg-cyan-400/10 text-cyan-300",
  "Tailoring CV": "border-lime-400/50 bg-lime-400/10 text-lime-300",
  Applying: "border-[#00ff88]/60 bg-[#00ff88]/15 text-[#00ff88] animate-pulse",
  "Action Needed - Manual Apply": "border-amber-400/60 bg-amber-400/15 text-amber-300",
  "Action Required": "border-amber-400/60 bg-amber-400/15 text-amber-300",
  Interview: "border-emerald-300 bg-emerald-400/20 text-emerald-200",
  Assessment: "border-teal-400/60 bg-teal-400/15 text-teal-200",
  Offer: "border-[#00ff88] bg-[#00ff88]/30 text-white",
  Rejected: "border-rose-500/50 bg-rose-500/10 text-rose-300",
  Failed: "border-rose-500/50 bg-rose-500/10 text-rose-300",
  "Skipped - Low Match": "border-slate-600/60 bg-slate-800/40 text-slate-400",
  "Skipped - Experience Mismatch": "border-orange-500/50 bg-orange-500/10 text-orange-300",
};

const QUICK_FILTERS = [
  "ALL",
  "Applied",
  "Action Needed - Manual Apply",
  "Dry Run Ready",
  "Tailoring CV",
  "Interview",
  "Skipped - Experience Mismatch",
  "Skipped - Low Match",
];

function formatDateTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString([], {
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function ApplicationsTable({
  applications,
  searchQuery,
  onSearchChange,
  statusFilter,
  onStatusFilterChange,
  recentlyUpdatedIds,
  onSelectApplication,
}: ApplicationsTableProps) {
  return (
    <section className="cyber-card rounded-xl p-4 flex flex-col h-[560px]">
      <div className="flex flex-col gap-3 border-b border-[#00ff88]/20 pb-3 mb-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-xs font-mono uppercase tracking-widest text-[#7cc9a0]">
            Live Jobs Applied ({applications.length})
          </h2>
        </div>

        <div className="relative w-full sm:w-64">
          <Search className="h-3.5 w-3.5 text-[#5ba37d] absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Filter company, role, location..."
            className="w-full rounded-lg border border-[#00ff88]/25 bg-[#020b07] pl-8 pr-3 py-1.5 text-xs font-mono text-[#e6fff2] placeholder:text-[#4c8566] focus:border-[#00ff88] focus:outline-none"
          />
        </div>
      </div>

      <div className="flex flex-wrap gap-1.5 mb-3">
        {QUICK_FILTERS.map((f) => (
          <button
            key={f}
            type="button"
            onClick={() => onStatusFilterChange(f)}
            className={`rounded px-2.5 py-1 text-[11px] font-mono transition-colors cursor-pointer ${
              statusFilter === f
                ? "bg-[#00ff88]/20 text-[#00ff88] border border-[#00ff88]/60"
                : "bg-[#020b07] text-[#7cc9a0] border border-[#00ff88]/15 hover:border-[#00ff88]/40"
            }`}
          >
            {f}
          </button>
        ))}
      </div>

      <div className="flex-1 overflow-auto">
        <table className="w-full text-left border-collapse">
          <thead className="sticky top-0 bg-[#05120c] text-[10px] font-mono uppercase tracking-widest text-[#7cc9a0] border-b border-[#00ff88]/20">
            <tr>
              <th className="py-2.5 px-3">Company / Role</th>
              <th className="py-2.5 px-3">Status</th>
              <th className="py-2.5 px-3">Platform</th>
              <th className="py-2.5 px-3 text-right">Fit</th>
              <th className="py-2.5 px-3">Updated</th>
              <th className="py-2.5 px-3 text-right">Links</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#00ff88]/10 text-xs">
            {applications.length === 0 ? (
              <tr>
                <td colSpan={6} className="py-12 text-center font-mono text-[#5ba37d]">
                  No applications match the current filter.
                </td>
              </tr>
            ) : (
              applications.map((app) => {
                const isFlashing = recentlyUpdatedIds.has(app.application_id);
                const badgeClass =
                  STATUS_BADGE[app.status] ??
                  "border-emerald-500/40 bg-emerald-500/10 text-emerald-300";

                return (
                  <tr
                    key={app.application_id}
                    onClick={() => onSelectApplication(app)}
                    className={`cursor-pointer transition-colors hover:bg-[#00ff88]/5 ${
                      isFlashing ? "animate-cyber-flash" : ""
                    }`}
                  >
                    <td className="py-2.5 px-3 max-w-[240px]">
                      <div className="font-semibold text-[#e6fff2] truncate">
                        {app.company}
                      </div>
                      <div className="text-[#8ad9ae] truncate">{app.role_title}</div>
                      {app.location && (
                        <div className="text-[11px] font-mono text-[#5ba37d] truncate">
                          {app.location}
                        </div>
                      )}
                    </td>
                    <td className="py-2.5 px-3 whitespace-nowrap">
                      <span
                        className={`inline-block rounded border px-2 py-0.5 text-[11px] font-mono ${badgeClass}`}
                      >
                        {app.status}
                      </span>
                    </td>
                    <td className="py-2.5 px-3 font-mono text-[11px] text-[#9be8be] whitespace-nowrap">
                      {app.platform}
                    </td>
                    <td className="py-2.5 px-3 text-right font-mono tabular-nums">
                      {app.fit_score > 0 ? (
                        <span className="text-[#00ff88] font-semibold">
                          {app.fit_score}%
                        </span>
                      ) : (
                        <span className="text-[#5ba37d]">—</span>
                      )}
                    </td>
                    <td className="py-2.5 px-3 font-mono text-[11px] text-[#7cc9a0] whitespace-nowrap tabular-nums">
                      {formatDateTime(app.applied_at || app.updated_at)}
                    </td>
                    <td
                      className="py-2.5 px-3 text-right whitespace-nowrap"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="inline-flex items-center gap-2">
                        {app.job_url && (
                          <a
                            href={app.job_url}
                            target="_blank"
                            rel="noreferrer"
                            title={`Open Job Posting (${app.source || "linkedin"})`}
                            className="text-[#7cc9a0] hover:text-[#00ff88]"
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        )}
                        {app.tailored_cv_drive_url && (
                          <a
                            href={app.tailored_cv_drive_url}
                            target="_blank"
                            rel="noreferrer"
                            title="Open Tailored CV"
                            className="text-[#7cc9a0] hover:text-[#00ff88]"
                          >
                            <FileText className="h-3.5 w-3.5" />
                          </a>
                        )}
                        {app.gmail_thread_url && (
                          <a
                            href={app.gmail_thread_url}
                            target="_blank"
                            rel="noreferrer"
                            title="Open Gmail Thread"
                            className="text-[#7cc9a0] hover:text-[#00ff88]"
                          >
                            <Mail className="h-3.5 w-3.5" />
                          </a>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
