import { Database, ExternalLink, FileText, Mail, Search } from "lucide-react";
import type { ApplicationItem } from "../types/jobhunter";
import { CyberButton, CyberInput, CyberPanel, HudBadge } from "./ui";
import type { HudBadgeTone } from "./ui";

interface ApplicationsTableProps {
  applications: ApplicationItem[];
  searchQuery: string;
  onSearchChange: (value: string) => void;
  statusFilter: string;
  onStatusFilterChange: (value: string) => void;
  recentlyUpdatedIds: Set<string>;
  onSelectApplication: (app: ApplicationItem) => void;
}

const STATUS_TONE: Record<string, { tone: HudBadgeTone; pulse?: boolean }> = {
  Applied: { tone: "green" },
  "Applied (Confirmed)": { tone: "green" },
  "Dry Run Ready": { tone: "cyan" },
  "Tailoring CV": { tone: "yellow" },
  Applying: { tone: "cyan", pulse: true },
  "Action Needed - Manual Apply": { tone: "yellow" },
  "Action Required": { tone: "yellow" },
  Interview: { tone: "green", pulse: true },
  Assessment: { tone: "cyan" },
  Offer: { tone: "green" },
  Rejected: { tone: "crimson" },
  Failed: { tone: "crimson" },
  "Skipped - Low Match": { tone: "neutral" },
  "Skipped - Experience Mismatch": { tone: "yellow" },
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
    <CyberPanel
      title={`Live Jobs Applied (${applications.length})`}
      tag="DB-04"
      icon={<Database className="h-4 w-4" />}
      headerRight={
        <CyberInput
          value={searchQuery}
          onChange={onSearchChange}
          placeholder="Filter company, role, location..."
          aria-label="Filter applications by company, role, location, or platform"
          icon={<Search className="h-3.5 w-3.5" />}
          containerClassName="w-full sm:w-64"
        />
      }
      className="h-[580px]"
      innerClassName="p-4 flex flex-col h-full"
    >
      <div
        className="flex flex-wrap gap-1.5 mb-3"
        role="group"
        aria-label="Status quick filters"
      >
        {QUICK_FILTERS.map((f) => (
          <CyberButton
            key={f}
            variant="secondary"
            size="xs"
            active={statusFilter === f}
            aria-pressed={statusFilter === f}
            onClick={() => onStatusFilterChange(f)}
          >
            {f}
          </CyberButton>
        ))}
      </div>

      <div className="flex-1 overflow-auto border border-white/8 bg-[#07080d]/70">
        <table className="w-full text-left border-collapse">
          <thead className="sticky top-0 z-10 bg-[#0d1017] text-[10px] font-mono uppercase tracking-widest text-[#8b949e] border-b border-[#00f0ff]/20">
            <tr>
              <th scope="col" className="py-2.5 px-3 font-medium">
                Company / Role
              </th>
              <th scope="col" className="py-2.5 px-3 font-medium">
                Status
              </th>
              <th scope="col" className="py-2.5 px-3 font-medium">
                Platform
              </th>
              <th scope="col" className="py-2.5 px-3 text-right font-medium">
                Fit
              </th>
              <th scope="col" className="py-2.5 px-3 font-medium">
                Updated
              </th>
              <th scope="col" className="py-2.5 px-3 text-right font-medium">
                Links
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/6 text-xs">
            {applications.length === 0 ? (
              <tr>
                <td
                  colSpan={6}
                  className="py-12 text-center font-mono text-[#8b949e]"
                >
                  <span className="text-[#00f0ff] mr-2">&gt;</span>
                  No applications match the current filter.
                </td>
              </tr>
            ) : (
              applications.map((app) => {
                const isFlashing = recentlyUpdatedIds.has(app.application_id);
                const statusMeta = STATUS_TONE[app.status] ?? { tone: "cyan" };

                return (
                  <tr
                    key={app.application_id}
                    tabIndex={0}
                    role="button"
                    aria-label={`Inspect application for ${app.company} — ${app.role_title}`}
                    onClick={() => onSelectApplication(app)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelectApplication(app);
                      }
                    }}
                    className={`cursor-pointer transition-mech hover:bg-[#00f0ff]/[0.05] focus-visible:outline-none focus-visible:bg-[#00f0ff]/[0.08] focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-[#00f0ff] ${
                      isFlashing ? "animate-cyber-flash" : ""
                    }`}
                  >
                    <td className="py-2.5 px-3 max-w-[240px]">
                      <div className="font-semibold text-[#e6edf3] truncate">
                        {app.company}
                      </div>
                      <div className="text-[#c9d1d9] truncate">
                        {app.role_title}
                      </div>
                      {app.location && (
                        <div className="text-[11px] font-mono text-[#8b949e] truncate">
                          {app.location}
                        </div>
                      )}
                    </td>
                    <td className="py-2.5 px-3 whitespace-nowrap">
                      <HudBadge
                        tone={statusMeta.tone}
                        dot={Boolean(statusMeta.pulse)}
                        pulse={Boolean(statusMeta.pulse)}
                      >
                        {app.status}
                      </HudBadge>
                    </td>
                    <td className="py-2.5 px-3 font-mono text-[11px] text-[#c9d1d9] whitespace-nowrap">
                      {app.platform}
                    </td>
                    <td className="py-2.5 px-3 text-right font-mono tabular-nums">
                      {app.fit_score > 0 ? (
                        <span
                          className={`font-semibold ${
                            app.fit_score >= 80
                              ? "text-[#00ff9f]"
                              : app.fit_score >= 60
                              ? "text-[#00f0ff]"
                              : "text-[#fcee0a]"
                          }`}
                        >
                          {app.fit_score}%
                        </span>
                      ) : (
                        <span className="text-[#8b949e]">—</span>
                      )}
                    </td>
                    <td className="py-2.5 px-3 font-mono text-[11px] text-[#8b949e] whitespace-nowrap tabular-nums">
                      {formatDateTime(app.applied_at || app.updated_at)}
                    </td>
                    <td
                      className="py-2.5 px-3 text-right whitespace-nowrap"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="inline-flex items-center gap-1.5">
                        {app.job_url && (
                          <a
                            href={app.job_url}
                            target="_blank"
                            rel="noreferrer"
                            title={`Open Job Posting (${app.source || "linkedin"})`}
                            aria-label={`Open job posting for ${app.company}`}
                            className="p-1 text-[#8b949e] hover:text-[#00f0ff] transition-mech focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#00f0ff]"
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
                            aria-label={`Open tailored CV for ${app.company}`}
                            className="p-1 text-[#8b949e] hover:text-[#00f0ff] transition-mech focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#00f0ff]"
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
                            aria-label={`Open Gmail thread for ${app.company}`}
                            className="p-1 text-[#8b949e] hover:text-[#00f0ff] transition-mech focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#00f0ff]"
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
    </CyberPanel>
  );
}
