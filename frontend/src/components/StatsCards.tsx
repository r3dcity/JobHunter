import type { DashboardStats } from "../types/jobhunter";

interface StatsCardsProps {
  stats: DashboardStats;
  activeFilter: string;
  onSelectFilter: (statusFilter: string) => void;
}

export function StatsCards({ stats, activeFilter, onSelectFilter }: StatsCardsProps) {
  const byStatus = stats.by_status || {};
  const appliedCount =
    (byStatus["Applied"] ?? 0) + (byStatus["Applied (Confirmed)"] ?? 0);
  const interviewOfferCount =
    (byStatus["Interview"] ?? 0) +
    (byStatus["Assessment"] ?? 0) +
    (byStatus["Offer"] ?? 0);
  const manualCount =
    (byStatus["Action Needed - Manual Apply"] ?? 0) +
    (byStatus["Action Required"] ?? 0);
  const dryRunCount = byStatus["Dry Run Ready"] ?? 0;
  const skippedCount = byStatus["Skipped - Low Match"] ?? 0;

  const cards = [
    { label: "ALL JOBS", value: stats.total, filter: "ALL" },
    { label: "APPLIED TODAY", value: stats.applied_today, filter: "Applied" },
    { label: "TOTAL APPLIED", value: appliedCount, filter: "Applied" },
    { label: "INTERVIEW / OFFER", value: interviewOfferCount, filter: "Interview" },
    { label: "MANUAL ACTION", value: manualCount, filter: "Action Needed - Manual Apply" },
    { label: "DRY RUN READY", value: dryRunCount, filter: "Dry Run Ready" },
    { label: "SKIPPED", value: skippedCount, filter: "Skipped - Low Match" },
  ];

  return (
    <section className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
      {cards.map((card) => {
        const selected = activeFilter === card.filter && card.label !== "APPLIED TODAY";
        return (
          <button
            key={card.label}
            type="button"
            onClick={() => onSelectFilter(card.filter)}
            className={`cyber-card rounded-lg px-3.5 py-3 text-left transition-all cursor-pointer hover:border-[#00ff88]/50 ${
              selected ? "border-[#00ff88] bg-[#00ff88]/10" : ""
            }`}
          >
            <div className="text-[10px] font-mono uppercase tracking-widest text-[#7cc9a0]">
              {card.label}
            </div>
            <div className="mt-1 text-2xl font-bold font-mono tabular-nums text-[#e6fff2]">
              {card.value}
            </div>
          </button>
        );
      })}
    </section>
  );
}
