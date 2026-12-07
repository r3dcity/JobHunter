import { ExternalLink, FileText, Mail, X } from "lucide-react";
import type { ApplicationItem } from "../types/jobhunter";

interface ApplicationDetailDrawerProps {
  application: ApplicationItem | null;
  onClose: () => void;
}

export function ApplicationDetailDrawer({
  application,
  onClose,
}: ApplicationDetailDrawerProps) {
  if (!application) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/70 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="cyber-card h-full w-full max-w-lg overflow-y-auto p-6 flex flex-col gap-5 border-l border-[#00ff88]/40 rounded-none"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-[#00ff88]/20 pb-4">
          <div>
            <div className="text-xs font-mono uppercase tracking-widest text-[#00ff88]">
              {application.application_id}
            </div>
            <h2 className="mt-1 text-xl font-bold text-[#e6fff2]">
              {application.company}
            </h2>
            <p className="text-sm text-[#9be8be]">{application.role_title}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-[#00ff88]/30 p-1.5 text-[#7cc9a0] hover:text-[#00ff88] hover:border-[#00ff88] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="grid grid-cols-2 gap-3 text-xs font-mono">
          <div className="rounded-lg border border-[#00ff88]/20 bg-[#020b07] p-3">
            <div className="text-[#5ba37d]">STATUS</div>
            <div className="mt-1 text-[#00ff88] font-semibold">{application.status}</div>
          </div>
          <div className="rounded-lg border border-[#00ff88]/20 bg-[#020b07] p-3">
            <div className="text-[#5ba37d]">FIT SCORE</div>
            <div className="mt-1 text-[#e6fff2] font-semibold">
              {application.fit_score > 0 ? `${application.fit_score}%` : "—"}
            </div>
          </div>
          <div className="rounded-lg border border-[#00ff88]/20 bg-[#020b07] p-3">
            <div className="text-[#5ba37d]">PLATFORM</div>
            <div className="mt-1 text-[#e6fff2]">{application.platform}</div>
          </div>
          <div className="rounded-lg border border-[#00ff88]/20 bg-[#020b07] p-3">
            <div className="text-[#5ba37d]">LOCATION</div>
            <div className="mt-1 text-[#e6fff2]">{application.location || "—"}</div>
          </div>
        </div>

        {application.fit_reasoning && (
          <div>
            <h3 className="text-xs font-mono uppercase tracking-widest text-[#7cc9a0] mb-1.5">
              Fit Reasoning
            </h3>
            <div className="rounded-lg border border-[#00ff88]/20 bg-[#020b07] p-3 text-xs leading-relaxed text-[#d6ffe9]">
              {application.fit_reasoning}
            </div>
          </div>
        )}

        {application.notes && (
          <div>
            <h3 className="text-xs font-mono uppercase tracking-widest text-amber-300 mb-1.5">
              Notes / Blocker Details
            </h3>
            <div className="rounded-lg border border-amber-400/30 bg-amber-950/20 p-3 text-xs font-mono leading-relaxed text-amber-200">
              {application.notes}
            </div>
          </div>
        )}

        {application.last_email_summary && (
          <div>
            <h3 className="text-xs font-mono uppercase tracking-widest text-[#7cc9a0] mb-1.5">
              Latest Email Summary
            </h3>
            <div className="rounded-lg border border-[#00ff88]/20 bg-[#020b07] p-3 text-xs leading-relaxed text-[#d6ffe9]">
              {application.last_email_summary}
            </div>
          </div>
        )}

        <div className="flex flex-wrap gap-2.5 pt-2 border-t border-[#00ff88]/20 text-xs font-mono">
          {application.job_url && (
            <a
              href={application.job_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#00ff88]/40 bg-[#00ff88]/10 px-3 py-2 text-[#00ff88] hover:bg-[#00ff88]/20"
            >
              <ExternalLink className="h-3.5 w-3.5" />
              LinkedIn Job
            </a>
          )}
          {application.external_url && (
            <a
              href={application.external_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-400/40 bg-emerald-400/10 px-3 py-2 text-emerald-300 hover:bg-emerald-400/20"
            >
              <ExternalLink className="h-3.5 w-3.5" />
              External ATS
            </a>
          )}
          {application.tailored_cv_drive_url && (
            <a
              href={application.tailored_cv_drive_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-400/40 bg-cyan-400/10 px-3 py-2 text-cyan-300 hover:bg-cyan-400/20"
            >
              <FileText className="h-3.5 w-3.5" />
              Tailored CV
            </a>
          )}
          {application.gmail_thread_url && (
            <a
              href={application.gmail_thread_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg border border-lime-400/40 bg-lime-400/10 px-3 py-2 text-lime-300 hover:bg-lime-400/20"
            >
              <Mail className="h-3.5 w-3.5" />
              Gmail Thread
            </a>
          )}
        </div>
      </div>
    </div>
  );
}
