import { useEffect, useState } from "react";

export interface CountdownResult {
  remainingSeconds: number;
  formatted: string;
  progressPercent: number;
  isActive: boolean;
}

function formatDuration(totalSec: number): string {
  const clamped = Math.max(0, Math.floor(totalSec));
  const hours = Math.floor(clamped / 3600);
  const minutes = Math.floor((clamped % 3600) / 60);
  const seconds = clamped % 60;
  const mm = String(minutes).padStart(2, "0");
  const ss = String(seconds).padStart(2, "0");
  if (hours > 0) {
    return `${String(hours).padStart(2, "0")}:${mm}:${ss}`;
  }
  return `${mm}:${ss}`;
}

export function useCountdown(
  targetAt: string | null,
  totalSeconds: number
): CountdownResult {
  const [nowMs, setNowMs] = useState(() => Date.now());

  useEffect(() => {
    if (!targetAt) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => {
      setNowMs(Date.now());
    }, 250);
    return () => window.clearInterval(id);
  }, [targetAt]);

  if (!targetAt) {
    return {
      remainingSeconds: 0,
      formatted: "00:00",
      progressPercent: 0,
      isActive: false,
    };
  }

  const targetMs = Date.parse(targetAt);
  if (Number.isNaN(targetMs)) {
    return {
      remainingSeconds: 0,
      formatted: "00:00",
      progressPercent: 0,
      isActive: false,
    };
  }

  const remainingMs = Math.max(0, targetMs - nowMs);
  const remainingSeconds = Math.ceil(remainingMs / 1000);
  const safeTotal = totalSeconds > 0 ? totalSeconds : Math.max(remainingSeconds, 1);
  const elapsed = Math.max(0, safeTotal - remainingMs / 1000);
  const progressPercent = Math.min(100, Math.max(0, (elapsed / safeTotal) * 100));

  return {
    remainingSeconds,
    formatted: formatDuration(remainingSeconds),
    progressPercent,
    isActive: remainingMs > 0,
  };
}
