export type EnginePhase =
  | "idle"
  | "starting"
  | "syncing_cv"
  | "searching"
  | "filtering"
  | "tailoring_cv"
  | "applying"
  | "cooling_down"
  | "polling_gmail"
  | "cap_reached"
  | "error";

export type CountdownKind = "cooldown" | "next_apply_cycle" | "next_gmail_poll" | "none";
export type ActionLevel = "info" | "success" | "warning" | "error";

export interface CountdownState {
  kind: CountdownKind;
  label: string;
  target_at: string | null;
  total_seconds: number;
}

export interface CurrentJobInfo {
  application_id: string;
  linkedin_job_id: string;
  company: string;
  role_title: string;
  location: string;
  platform: string;
  fit_score: number;
}

export interface LiveActionEvent {
  id: number;
  timestamp: string;
  level: ActionLevel;
  phase: EnginePhase;
  message: string;
  company: string;
  role_title: string;
  linkedin_job_id: string;
  application_id: string;
}

export interface EngineStatusSnapshot {
  phase: EnginePhase;
  is_running: boolean;
  dry_run: boolean;
  adapt_cv: boolean;
  daily_cap: number;
  applied_today: number;
  current_profile: string;
  current_job: CurrentJobInfo | null;
  current_action: string;
  countdown: CountdownState;
  next_apply_at: string | null;
  next_gmail_poll_at: string | null;
  last_error: string;
  updated_at: string;
}

export interface ApplicationItem {
  id: number;
  application_id: string;
  linkedin_job_id: string;
  source?: string;
  required_yoe_min?: number | null;
  required_yoe_max?: number | null;
  company: string;
  role_title: string;
  location: string;
  platform: string;
  job_url: string;
  external_url: string;
  fit_score: number;
  fit_reasoning: string;
  status: string;
  applied_at: string | null;
  tailored_cv_drive_url: string;
  last_email_at: string | null;
  last_email_summary: string;
  gmail_thread_url: string;
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface DashboardStats {
  total: number;
  applied_today: number;
  by_status: Record<string, number>;
  by_platform: Record<string, number>;
}

export interface DashboardPayload {
  status: EngineStatusSnapshot;
  stats: DashboardStats;
  recent_actions: LiveActionEvent[];
  applications: ApplicationItem[];
  total_applications: number;
}
