import { useEffect, useRef, useState } from "react";
import type {
  ApplicationItem,
  DashboardPayload,
  DashboardStats,
  EngineStatusSnapshot,
  LiveActionEvent,
} from "../types/jobhunter";

export type StreamConnection = "connecting" | "connected" | "reconnecting";

export interface JobHunterStreamState {
  connection: StreamConnection;
  status: EngineStatusSnapshot | null;
  stats: DashboardStats;
  actions: LiveActionEvent[];
  applications: ApplicationItem[];
  recentlyUpdatedIds: Set<string>;
  error: string | null;
}

const EMPTY_STATS: DashboardStats = {
  total: 0,
  applied_today: 0,
  by_status: {},
  by_platform: {},
};

export function useJobHunterStream(): JobHunterStreamState {
  const [connection, setConnection] = useState<StreamConnection>("connecting");
  const [status, setStatus] = useState<EngineStatusSnapshot | null>(null);
  const [stats, setStats] = useState<DashboardStats>(EMPTY_STATS);
  const [actions, setActions] = useState<LiveActionEvent[]>([]);
  const [applications, setApplications] = useState<ApplicationItem[]>([]);
  const [recentlyUpdatedIds, setRecentlyUpdatedIds] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const flashTimers = useRef<Record<string, number>>({});

  useEffect(() => {
    let closed = false;

    const markUpdated = (appId: string) => {
      setRecentlyUpdatedIds((prev) => {
        const next = new Set(prev);
        next.add(appId);
        return next;
      });
      if (flashTimers.current[appId]) {
        window.clearTimeout(flashTimers.current[appId]);
      }
      flashTimers.current[appId] = window.setTimeout(() => {
        setRecentlyUpdatedIds((prev) => {
          const next = new Set(prev);
          next.delete(appId);
          return next;
        });
      }, 2400);
    };

    // Initial REST fetch so UI renders immediately even before SSE handshake completes
    fetch("/api/dashboard")
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json() as Promise<DashboardPayload>;
      })
      .then((payload) => {
        if (closed) return;
        setStatus(payload.status);
        setStats(payload.stats);
        setActions(payload.recent_actions);
        setApplications(payload.applications);
        setError(null);
      })
      .catch((err: unknown) => {
        if (!closed) {
          setError(err instanceof Error ? err.message : "Failed to load dashboard");
        }
      });

    const source = new EventSource("/api/events");

    source.onopen = () => {
      if (!closed) {
        setConnection("connected");
        setError(null);
      }
    };

    source.onerror = () => {
      if (!closed) {
        setConnection("reconnecting");
      }
    };

    source.addEventListener("snapshot", (ev) => {
      if (closed) return;
      const payload = JSON.parse((ev as MessageEvent).data) as DashboardPayload;
      setStatus(payload.status);
      setStats(payload.stats);
      setActions(payload.recent_actions);
      setApplications(payload.applications);
      setConnection("connected");
    });

    source.addEventListener("status", (ev) => {
      if (closed) return;
      const nextStatus = JSON.parse((ev as MessageEvent).data) as EngineStatusSnapshot;
      setStatus(nextStatus);
    });

    source.addEventListener("stats", (ev) => {
      if (closed) return;
      const nextStats = JSON.parse((ev as MessageEvent).data) as DashboardStats;
      setStats(nextStats);
    });

    source.addEventListener("action", (ev) => {
      if (closed) return;
      const item = JSON.parse((ev as MessageEvent).data) as LiveActionEvent;
      setActions((prev) => [item, ...prev.filter((a) => a.id !== item.id)].slice(0, 150));
    });

    source.addEventListener("application", (ev) => {
      if (closed) return;
      const item = JSON.parse((ev as MessageEvent).data) as ApplicationItem;
      setApplications((prev) => {
        const filtered = prev.filter((a) => a.application_id !== item.application_id);
        return [item, ...filtered];
      });
      markUpdated(item.application_id);
    });

    return () => {
      closed = true;
      source.close();
      Object.values(flashTimers.current).forEach((t) => window.clearTimeout(t));
    };
  }, []);

  return {
    connection,
    status,
    stats,
    actions,
    applications,
    recentlyUpdatedIds,
    error,
  };
}
