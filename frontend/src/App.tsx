import { useMemo, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { ApplicationDetailDrawer } from "./components/ApplicationDetailDrawer";
import { ApplicationsTable } from "./components/ApplicationsTable";
import { HeaderBar } from "./components/HeaderBar";
import { LiveActionFeed } from "./components/LiveActionFeed";
import { StatsCards } from "./components/StatsCards";
import { StatusOverviewGrid } from "./components/StatusOverviewGrid";
import { useJobHunterStream } from "./hooks/useJobHunterStream";
import type { ApplicationItem } from "./types/jobhunter";

export function App() {
  const {
    connection,
    status,
    stats,
    actions,
    applications,
    recentlyUpdatedIds,
    error,
  } = useJobHunterStream();

  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [selectedApp, setSelectedApp] = useState<ApplicationItem | null>(null);

  const filteredApps = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return applications.filter((app) => {
      if (statusFilter !== "ALL") {
        if (statusFilter === "Interview") {
          if (!["Interview", "Assessment", "Offer"].includes(app.status)) {
            return false;
          }
        } else if (app.status !== statusFilter) {
          return false;
        }
      }
      if (!q) return true;
      return (
        app.company.toLowerCase().includes(q) ||
        app.role_title.toLowerCase().includes(q) ||
        app.location.toLowerCase().includes(q) ||
        app.platform.toLowerCase().includes(q)
      );
    });
  }, [applications, searchQuery, statusFilter]);

  return (
    <>
      <div className="cyber-scanlines" aria-hidden="true" />

      <main className="relative z-10 min-h-screen px-4 py-5 sm:px-6 lg:px-8 max-w-[1480px] mx-auto space-y-5">
        <HeaderBar connection={connection} status={status} />

        {error && (
          <div
            role="alert"
            className="flex items-center gap-2.5 border border-[#ff003c]/50 bg-[#ff003c]/10 px-4 py-2.5 text-xs font-mono text-[#ff6b8d] cyber-chamfer-sm"
          >
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>TELEMETRY WARNING // {error}</span>
          </div>
        )}

        <StatusOverviewGrid status={status} />

        <StatsCards
          stats={stats}
          activeFilter={statusFilter}
          onSelectFilter={setStatusFilter}
        />

        <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
          <div className="xl:col-span-2">
            <ApplicationsTable
              applications={filteredApps}
              searchQuery={searchQuery}
              onSearchChange={setSearchQuery}
              statusFilter={statusFilter}
              onStatusFilterChange={setStatusFilter}
              recentlyUpdatedIds={recentlyUpdatedIds}
              onSelectApplication={setSelectedApp}
            />
          </div>
          <div className="xl:col-span-1">
            <LiveActionFeed actions={actions} />
          </div>
        </div>

        <ApplicationDetailDrawer
          application={selectedApp}
          onClose={() => setSelectedApp(null)}
        />
      </main>
    </>
  );
}

export default App;
