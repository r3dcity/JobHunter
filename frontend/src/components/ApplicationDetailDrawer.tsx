import { useEffect } from "react";
import { ExternalLink, FileText, Mail, X } from "lucide-react";
import type { ApplicationItem } from "../types/jobhunter";
import { CyberButton, HudBadge } from "./ui";

interface ApplicationDetailDrawerProps {
  application: ApplicationItem | null;
  onClose: () => void;
}

export function ApplicationDetailDrawer({
  application,
  onClose,
}: ApplicationDetailDrawerProps) {
  useEffect(() => {
    if (!application) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [application, onClose]);

  if (!application) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="drawer-company-title"
      className="fixed inset-0 z-50 flex justify-end bg-[#07080d]/80 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="h-full w-full max-w-lg overflow-y-auto bg-[#0d1017] border-l border-[#00f0ff]/35 p-6 flex flex-col gap-5 relative"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-[#00f0ff]/20 pb-4">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-[11px] font-mono uppercase tracking-widest text-[#00f0ff]">
                {application.application_id}
              </span>
              <span className="text-[10px] font-mono text-[#8b949e]">
                [DOSSIER]
              </span>
            </div>
            <h2
              id="drawer-company-title"
              className="mt-1.5 font-display-hud text-xl font-bold uppercase text-[#e6edf3] truncate"
            >
              {application.company}
            </h2>
            <p className="mt-0.5 text-sm text-[#c9d1d9]">
              {application.role_title}
            </p>
          </div>
          <CyberButton
            variant="secondary"
            size="xs"
            onClick={onClose}
            aria-label="Close application dossier"
          >
            <X className="h-4 w-4" />
          </CyberButton>
        </div>

        <div className="grid grid-cols-2 gap-3 text-xs font-mono">
          <div className="border border-[#00f0ff]/20 bg-[#07080d] p-3 cyber-chamfer-sm">
            <div className="text-[10px] uppercase tracking-widest text-[#8b949e]">
              Status
            </div>
            <div className="mt-1.5">
              <HudBadge tone="cyan">{application.status}</HudBadge>
            </div>
          </div>

          <div className="border border-[#00f0ff]/20 bg-[#07080d] p-3 cyber-chamfer-sm">
            <div className="text-[10px] uppercase tracking-widest text-[#8b949e]">
              Fit Score
            </div>
            <div className="mt-1.5 text-base font-bold tabular-nums text-[#00ff9f]">
              {application.fit_score > 0 ? `${application.fit_score}%` : "—"}
            </div>
          </div>

          <div className="border border-white/10 bg-[#07080d] p-3 cyber-chamfer-sm">
            <div className="text-[10px] uppercase tracking-widest text-[#8b949e]">
              Platform
            </div>
            <div className="mt-1 text-[#e6edf3]">{application.platform}</div>
          </div>

          <div className="border border-white/10 bg-[#07080d] p-3 cyber-chamfer-sm">
            <div className="text-[10px] uppercase tracking-widest text-[#8b949e]">
              Location
            </div>
            <div className="mt-1 text-[#e6edf3]">
              {application.location || "—"}
            </div>
          </div>
        </div>

        {application.fit_reasoning && (
          <div>
            <h3 className="font-display-hud text-xs font-semibold uppercase text-[#8b949e] mb-2">
              Fit Reasoning
            </h3>
            <div className="border border-white/10 bg-[#07080d] p-3.5 text-xs leading-relaxed text-[#e6edf3] cyber-chamfer-sm">
              {application.fit_reasoning}
            </div>
          </div>
        )}

        {application.notes && (
          <div>
            <h3 className="font-display-hud text-xs font-semibold uppercase text-[#fcee0a] mb-2">
              Notes / Blocker Details
            </h3>
            <div className="border border-[#fcee0a]/35 bg-[#fcee0a]/[0.05] p-3.5 text-xs font-mono leading-relaxed text-[#e6edf3] cyber-chamfer-sm">
              {application.notes}
            </div>
          </div>
        )}

        {application.last_email_summary && (
          <div>
            <h3 className="font-display-hud text-xs font-semibold uppercase text-[#8b949e] mb-2">
              Latest Email Summary
            </h3>
            <div className="border border-white/10 bg-[#07080d] p-3.5 text-xs leading-relaxed text-[#e6edf3] cyber-chamfer-sm">
              {application.last_email_summary}
            </div>
          </div>
        )}

        <div className="flex flex-wrap gap-2.5 pt-4 mt-auto border-t border-[#00f0ff]/18">
          {application.job_url && (
            <CyberButton
              variant="primary"
              size="sm"
              glitch
              href={application.job_url}
              target="_blank"
              rel="noreferrer"
              icon={<ExternalLink className="h-3.5 w-3.5" />}
            >
              LinkedIn Job
            </CyberButton>
          )}
          {application.external_url && (
            <CyberButton
              variant="secondary"
              size="sm"
              href={application.external_url}
              target="_blank"
              rel="noreferrer"
              icon={<ExternalLink className="h-3.5 w-3.5" />}
            >
              External ATS
            </CyberButton>
          )}
          {application.tailored_cv_drive_url && (
            <CyberButton
              variant="secondary"
              size="sm"
              href={application.tailored_cv_drive_url}
              target="_blank"
              rel="noreferrer"
              icon={<FileText className="h-3.5 w-3.5" />}
            >
              Tailored CV
            </CyberButton>
          )}
          {application.gmail_thread_url && (
            <CyberButton
              variant="secondary"
              size="sm"
              href={application.gmail_thread_url}
              target="_blank"
              rel="noreferrer"
              icon={<Mail className="h-3.5 w-3.5" />}
            >
              Gmail Thread
            </CyberButton>
          )}
        </div>
      </div>
    </div>
  );
}
