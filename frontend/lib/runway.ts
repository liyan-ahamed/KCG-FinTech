import { daysBetween } from "./format";

export interface TimelinePoint {
  date: string;
  closing_paise: number;
}

export interface Runway {
  /** Days until the projected balance first drops below the minimum; `horizon` if it never does. */
  days: number;
  /** True when the balance stays above the minimum for the whole horizon. */
  beyondHorizon: boolean;
  horizon: number;
  /** 0–100 share of the horizon covered, for the meter. */
  percent: number;
  lowPoint: { date: string; balance_paise: number } | null;
  shortageDate: string | null;
}

/** "Days of cash left" from a projected daily timeline (first row = today). */
export function computeRunway(timeline: TimelinePoint[], minimumPaise = 0): Runway {
  if (timeline.length === 0) {
    return { days: 0, beyondHorizon: false, horizon: 0, percent: 0, lowPoint: null, shortageDate: null };
  }
  const start = timeline[0].date;
  const horizon = daysBetween(start, timeline[timeline.length - 1].date);
  let low = timeline[0];
  let shortage: TimelinePoint | null = null;
  for (const point of timeline) {
    if (point.closing_paise < low.closing_paise) low = point;
    if (!shortage && point.closing_paise < minimumPaise) shortage = point;
  }
  const days = shortage ? Math.max(0, daysBetween(start, shortage.date)) : horizon;
  return {
    days,
    beyondHorizon: !shortage,
    horizon,
    percent: horizon > 0 ? Math.round((Math.min(days, horizon) / horizon) * 100) : 0,
    lowPoint: { date: low.date, balance_paise: low.closing_paise },
    shortageDate: shortage?.date ?? null,
  };
}

export function runwayLabel(runway: Runway): string {
  if (runway.beyondHorizon) return `${runway.horizon}+`;
  return String(runway.days);
}
