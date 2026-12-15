import type { CashBalance } from "./api/types";
import type { CashFlow } from "./api/contracts";
import type { ChartPoint } from "@/components/forecast/cash-chart";

/** Merge verified past balances with the three projected scenarios into chart rows. */
export function buildChartData(forecast: CashFlow, balances: CashBalance[], pastDays = 30, futureDays = 90): ChartPoint[] {
  const expected = forecast.scenarios.expected?.timeline ?? [];
  const low = new Map((forecast.scenarios.conservative?.timeline ?? []).map((r) => [r.date, r.closing_paise]));
  const high = new Map((forecast.scenarios.optimistic?.timeline ?? []).map((r) => [r.date, r.closing_paise]));
  const start = new Date(forecast.start_date).getTime();
  const actualByDay = new Map<string, number>();
  for (const b of [...balances].sort((a, b) => (a.as_of < b.as_of ? -1 : 1))) {
    const day = b.as_of.slice(0, 10);
    if (start - new Date(day).getTime() <= pastDays * 86_400_000) actualByDay.set(day, b.balance_paise);
  }
  const rows: ChartPoint[] = [...actualByDay]
    .filter(([day]) => day < forecast.start_date)
    .map(([date, actual]) => ({ date, actual }));
  expected.slice(0, futureDays + 1).forEach((row, i) => {
    const a = low.get(row.date) ?? row.closing_paise;
    const b = high.get(row.date) ?? row.closing_paise;
    rows.push({
      date: row.date,
      // The forecast starts from today's actual balance so the two lines join.
      actual: i === 0 ? row.closing_paise : null,
      forecast: row.closing_paise,
      range: [Math.min(a, b), Math.max(a, b)],
    });
  });
  return rows;
}
