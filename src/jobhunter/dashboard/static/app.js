/* JobHunter Operations Console — Live SSE + Countdown Timer Interpolation */

(() => {
  "use strict";

  const state = {
    clockOffsetSec: 0, // server_epoch - client_epoch
    runtime: null,
    stats: null,
    applications: [],
    events: [],
    lastEventId: 0,
    autoScroll: true,
    activeFilter: "all",
    searchQuery: "",
    sseConnected: false,
  };

  const el = (id) => document.getElementById(id);

  function serverNowSec() {
    return Date.now() / 1000 + state.clockOffsetSec;
  }

  function formatDuration(sec) {
    if (sec === null || sec === undefined || !Number.isFinite(sec) || sec <= 0) {
      return "00:00";
    }
    const total = Math.max(0, Math.ceil(sec));
    const hrs = Math.floor(total / 3600);
    const mins = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    const mm = String(mins).padStart(2, "0");
    const ss = String(secs).padStart(2, "0");
    return hrs > 0 ? `${String(hrs).padStart(2, "0")}:${mm}:${ss}` : `${mm}:${ss}`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showToast(msg) {
    const t = el("toast");
    t.textContent = msg;
    t.classList.add("visible");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => t.classList.remove("visible"), 3200);
  }

  function setConnectionStatus(online, modeLabel) {
    const dot = el("conn-dot");
    const lbl = el("conn-label");
    dot.classList.toggle("online", online);
    dot.classList.toggle("offline", !online);
    lbl.textContent = online ? `Live (${modeLabel})` : "Disconnected — retrying...";
  }

  function applyPayload(payload) {
    if (!payload || !payload.runtime) return;

    const rt = payload.runtime;
    state.clockOffsetSec = rt.now_epoch - Date.now() / 1000;
    state.runtime = rt;
    state.stats = payload.stats || state.stats;
    state.applications = payload.applications || [];

    if (Array.isArray(payload.events) && payload.events.length > 0) {
      const seen = new Set(state.events.map((e) => e.id));
      for (const evt of payload.events) {
        if (!seen.has(evt.id)) {
          state.events.push(evt);
          state.lastEventId = Math.max(state.lastEventId, evt.id);
        }
      }
      if (state.events.length > 250) {
        state.events = state.events.slice(-250);
      }
      renderLogs();
    }

    renderHeaderAndPhase();
    renderKpis();
    renderApplications();
    tickTimers();
  }

  function renderHeaderAndPhase() {
    const rt = state.runtime;
    if (!rt) return;

    const runTag = el("tag-run-mode");
    runTag.textContent = rt.dry_run ? "DRY RUN" : "LIVE SUBMIT";
    runTag.className = `mode-tag ${rt.dry_run ? "dryrun" : "live"}`;

    const cvTag = el("tag-cv-mode");
    cvTag.textContent = rt.adapt_cv ? "ADAPT CV: ON" : "MASTER CV ONLY";

    const sheetBtn = el("btn-open-sheet");
    if (rt.sheet_url) {
      sheetBtn.href = rt.sheet_url;
      sheetBtn.style.display = "inline-flex";
    } else {
      sheetBtn.style.display = "none";
    }

    el("btn-trigger-apply").disabled = !rt.triggers_enabled;
    el("btn-trigger-gmail").disabled = !rt.triggers_enabled;
    el("engine-mode-label").textContent = `Mode: ${rt.mode || "idle"}`;

    const phase = rt.phase || "Idle";
    const pill = el("phase-pill");
    el("phase-text").textContent = phase;
    pill.classList.remove("active", "cooldown");
    if (phase.toLowerCase().includes("cool")) {
      pill.classList.add("cooldown");
    } else if (phase.toLowerCase() !== "idle") {
      pill.classList.add("active");
    }

    const job = rt.current_job;
    if (job && job.company) {
      const scoreSuffix = job.fit_score ? ` (Fit ${job.fit_score}/100)` : "";
      el("live-headline").textContent = `${job.company} — ${job.role_title || "Role"}${scoreSuffix}`;
      el("meta-platform").textContent = job.platform || "LinkedIn";
    } else {
      el("live-headline").textContent =
        phase === "Idle" ? "Waiting for next scheduled cycle" : phase;
      el("meta-platform").textContent = "—";
    }

    el("live-detail").textContent = rt.detail || "";
    el("meta-profile").textContent = rt.current_profile || "—";
    el("meta-min-fit").textContent = String(rt.min_fit_score ?? 70);
  }

  function renderKpis() {
    const st = state.stats;
    if (!st) return;

    const cap = Math.max(1, st.daily_cap || 15);
    const pct = Math.min(100, Math.round((st.applied_today / cap) * 100));
    el("kpi-today").textContent = `${st.applied_today} / ${st.daily_cap}`;
    el("kpi-today-pct").textContent = `${pct}%`;
    el("bar-daily-cap").style.width = `${pct}%`;

    el("kpi-total-applied").textContent = String(st.total_applied);
    el("kpi-dry-run-count").textContent = `${st.dry_run_ready} dry-run ready`;
    el("kpi-tracked-total").textContent = `${st.total_tracked} total jobs evaluated`;

    el("kpi-positive").textContent = String(st.positive_responses);
    el("kpi-rejected").textContent = `${st.rejected} rejected`;
    el("kpi-positive-breakdown").textContent =
      `${st.interviews} interviews · ${st.assessments} assessments · ${st.offers} offers`;

    el("kpi-manual").textContent = String(st.manual_needed);
    el("kpi-skipped").textContent = `${st.skipped_low_match} skipped (low fit / rules)`;
  }

  function renderLogs() {
    const viewport = el("log-viewport");
    if (state.events.length === 0) {
      viewport.innerHTML = `<div class="empty-state">Waiting for live engine events...</div>`;
      return;
    }

    viewport.innerHTML = state.events
      .map(
        (evt) => `
        <div class="log-entry">
          <span class="log-ts">${escapeHtml(evt.timestamp)}</span>
          <span class="log-lvl ${escapeHtml(evt.level)}">${escapeHtml(evt.level)}</span>
          <span class="log-msg">${escapeHtml(evt.message)}</span>
        </div>`
      )
      .join("");

    if (state.autoScroll) {
      viewport.scrollTop = viewport.scrollHeight;
    }
  }

  function classifyStatus(status) {
    const s = (status || "").toLowerCase();
    if (
      s.includes("interview") ||
      s.includes("assessment") ||
      s.includes("offer") ||
      s === "action required"
    ) {
      return "positive";
    }
    if (s.startsWith("applied")) return "applied";
    if (s.includes("dry run")) return "dryrun";
    if (s.includes("manual")) return "manual";
    if (s.includes("rejected")) return "rejected";
    if (s.includes("skipped")) return "skipped";
    return "other";
  }

  function renderApplications() {
    const tbody = el("apps-tbody");
    const q = state.searchQuery.trim().toLowerCase();

    const filtered = state.applications.filter((a) => {
      const bucket = classifyStatus(a.status);
      if (state.activeFilter === "applied" && bucket !== "applied" && bucket !== "dryrun") {
        return false;
      }
      if (state.activeFilter === "positive" && bucket !== "positive") return false;
      if (state.activeFilter === "manual" && bucket !== "manual") return false;
      if (state.activeFilter === "skipped" && bucket !== "skipped") return false;

      if (q) {
        const hay = `${a.company} ${a.role_title} ${a.platform} ${a.status} ${a.notes}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    el("ledger-count").textContent = `${filtered.length} rows`;

    if (filtered.length === 0) {
      tbody.innerHTML = `<tr><td colspan="5" class="empty-state">No matching applications in this view.</td></tr>`;
      return;
    }

    tbody.innerHTML = filtered
      .map((a) => {
        const bucket = classifyStatus(a.status);
        const links = [];
        if (a.job_url) {
          links.push(
            `<a class="ext-link" href="${escapeHtml(a.job_url)}" target="_blank" rel="noopener">Job</a>`
          );
        }
        if (a.cv_url) {
          links.push(
            `<a class="ext-link" href="${escapeHtml(a.cv_url)}" target="_blank" rel="noopener">CV</a>`
          );
        }
        if (a.gmail_url) {
          links.push(
            `<a class="ext-link" href="${escapeHtml(a.gmail_url)}" target="_blank" rel="noopener">Email</a>`
          );
        }
        const subNote = a.last_email_summary || a.notes || a.location || "";
        return `
          <tr>
            <td>
              <div class="role-cell-company">${escapeHtml(a.company)}</div>
              <div class="role-cell-title" title="${escapeHtml(subNote)}">${escapeHtml(a.role_title)}</div>
            </td>
            <td>${escapeHtml(a.platform)}</td>
            <td><span class="fit-pill">${a.fit_score ? `${a.fit_score}` : "—"}</span></td>
            <td><span class="status-badge ${bucket}">${escapeHtml(a.status)}</span></td>
            <td><div class="link-row">${links.join("") || "—"}</div></td>
          </tr>`;
      })
      .join("");
  }

  function updateSingleTimer(timerEl, barEl, targetEpoch, totalDurationSec, activeClass) {
    if (!targetEpoch) {
      timerEl.textContent = "—";
      timerEl.classList.remove("ticking", "scheduled");
      barEl.style.width = "0%";
      return;
    }
    const rem = targetEpoch - serverNowSec();
    if (rem <= 0) {
      timerEl.textContent = "Running";
      timerEl.classList.add(activeClass);
      barEl.style.width = "100%";
      return;
    }
    timerEl.textContent = formatDuration(rem);
    timerEl.classList.add(activeClass);
    const denom = Math.max(1, totalDurationSec || rem);
    const pct = Math.max(0, Math.min(100, ((denom - rem) / denom) * 100));
    barEl.style.width = `${pct.toFixed(1)}%`;
  }

  function tickTimers() {
    const rt = state.runtime;
    if (!rt) return;

    const now = serverNowSec();
    const uptime = Math.max(0, (rt.uptime_sec || 0) + (now - rt.now_epoch));
    el("uptime-label").textContent = `Uptime ${formatDuration(uptime)}`;

    const elapsedWrap = el("meta-job-elapsed");
    if (rt.job_started_epoch && rt.current_job) {
      const jobSec = Math.max(0, now - rt.job_started_epoch);
      elapsedWrap.innerHTML = `Job Elapsed: <strong>${jobSec.toFixed(0)}s</strong>`;
    } else {
      elapsedWrap.innerHTML = `Job Elapsed: <strong>—</strong>`;
    }

    updateSingleTimer(
      el("timer-cooldown"),
      el("bar-cooldown"),
      rt.cooldown_until_epoch,
      rt.cooldown_duration_sec,
      "ticking"
    );
    updateSingleTimer(
      el("timer-apply"),
      el("bar-apply"),
      rt.next_apply_epoch,
      rt.apply_interval_sec,
      "scheduled"
    );
    updateSingleTimer(
      el("timer-gmail"),
      el("bar-gmail"),
      rt.next_gmail_epoch,
      rt.gmail_interval_sec,
      "scheduled"
    );
  }

  async function pollSnapshotFallback() {
    try {
      const res = await fetch(`/api/snapshot?since_id=${state.lastEventId}`, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setConnectionStatus(true, "Polling");
      applyPayload(data);
    } catch {
      setConnectionStatus(false, "");
    }
  }

  function connectStream() {
    if (!window.EventSource) {
      setInterval(pollSnapshotFallback, 2000);
      pollSnapshotFallback();
      return;
    }

    const es = new EventSource("/api/stream");
    es.onopen = () => {
      state.sseConnected = true;
      setConnectionStatus(true, "SSE");
    };
    es.onmessage = (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        applyPayload(payload);
      } catch {}
    };
    es.onerror = () => {
      state.sseConnected = false;
      setConnectionStatus(false, "");
      es.close();
      setTimeout(() => {
        pollSnapshotFallback();
        connectStream();
      }, 3000);
    };
  }

  async function postTrigger(endpoint, label) {
    try {
      const res = await fetch(endpoint, { method: "POST" });
      const data = await res.json();
      showToast(data.message || `${label} requested.`);
    } catch {
      showToast(`Could not reach ${label} endpoint.`);
    }
  }

  // Wire UI interactions
  document.addEventListener("DOMContentLoaded", () => {
    el("btn-trigger-apply").addEventListener("click", () =>
      postTrigger("/api/trigger/apply", "Apply cycle")
    );
    el("btn-trigger-gmail").addEventListener("click", () =>
      postTrigger("/api/trigger/gmail", "Gmail poll")
    );

    el("btn-autoscroll").addEventListener("click", (e) => {
      state.autoScroll = !state.autoScroll;
      e.currentTarget.textContent = `Auto-scroll: ${state.autoScroll ? "ON" : "OFF"}`;
    });

    el("btn-clear-logs").addEventListener("click", () => {
      state.events = [];
      renderLogs();
    });

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.activeFilter = btn.getAttribute("data-filter") || "all";
        renderApplications();
      });
    });

    el("input-search-apps").addEventListener("input", (e) => {
      state.searchQuery = e.target.value || "";
      renderApplications();
    });

    setInterval(tickTimers, 250);
    connectStream();
  });
})();
