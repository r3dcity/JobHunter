"""Real-time HTML/CSS/JS web dashboard for monitoring JobHunter live actions, KPIs, and timers."""

from jobhunter.dashboard.server import DashboardServer, start_dashboard_background
from jobhunter.dashboard.state import DashboardLogHandler, dashboard_state

__all__ = [
    "DashboardLogHandler",
    "DashboardServer",
    "dashboard_state",
    "start_dashboard_background",
]
