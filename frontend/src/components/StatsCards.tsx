import type { DashboardStats } from "../types/jobhunter";
import { StatReadout } from "./ui";
import type { StatAccent } from "./ui";

interface StatsCardsProps {
  stats: DashboardStats;
  activeFilter: string;
  onSelectFilter: (statusFilter: string) => void;
}

export function StatsCards({
  stats,
  activeFilter,
  onSelectFilter,
}: StatsCardsProps) {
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

  const cards: Array<{
    label: string;
    value: number;
    filter: string;
    accent: StatAccent;
    tag: string;
  }> = [
    { label: "ALL JOBS", value: stats.total, filter: "ALL", accent: "cyan", tag: "01" },
    {
      label: "APPLIED TODAY",
      value: stats.applied_today,
      filter: "Applied",
      accent: "green",
      tag: "02",
    },
    {
      label: "TOTAL APPLIED",
      value: appliedCount,
      filter: "Applied",
      accent: "green",
      tag: "03",
    },
    {
      label: "INTERVIEW / OFFER",
      value: interviewOfferCount,
      filter: "Interview",
      accent: "green",
      tag: "04",
    },
    {
      label: "MANUAL ACTION",
      value: manualCount,
      filter: "Action Needed - Manual Apply",
      accent: "yellow",
      tag: "05",
    },
    {
      label: "DRY RUN READY",
      value: dryRunCount,
      filter: "Dry Run Ready",
      accent: "cyan",
      tag: "06",
    },
    {
      label: "SKIPPED",
      value: skippedCount,
      filter: "Skipped - Low Match",
      accent: "neutral",
      tag: "07",
    },
  ];

  return (
    <section
      aria-label="Application metric filters"
      className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7"
    >
      {cards.map((card) => {
        const selected =
          activeFilter === card.filter && card.label !== "APPLIED TODAY";
        return (
          <StatReadout
            key={card.label}
            label={card.label}
            value={card.value}
            tag={card.tag}
            accent={card.accent}
            active={selected}
            onClick={() => onSelectFilter(card.filter)}
          />
        );
      })}
    </section>
  );
}
