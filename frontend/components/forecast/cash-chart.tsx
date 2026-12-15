"use client";

import { Area, CartesianGrid, ComposedChart, Line, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { formatDate, formatINR, formatINRCompact } from "@/lib/format";

export interface ChartPoint {
  date: string;
  actual?: number | null;
  forecast?: number | null;
  range?: [number, number] | null;
  scenario?: number | null;
}

function TooltipBody({ active, payload, label }: { active?: boolean; payload?: { dataKey: string; value: unknown }[]; label?: string }) {
  if (!active || !payload?.length) return null;
  const get = (key: string) => payload.find((p) => p.dataKey === key)?.value;
  const range = get("range") as [number, number] | undefined;
  return (
    <div className="rounded-control border border-border bg-surface px-3 py-2 text-xs shadow-sm">
      <p className="mb-1 font-semibold">{formatDate(String(label))}</p>
      {get("actual") != null ? <p>Actual: {formatINR(Number(get("actual")))}</p> : null}
      {get("forecast") != null ? <p>Forecast: {formatINR(Number(get("forecast")))}</p> : null}
      {get("scenario") != null ? <p>With this: {formatINR(Number(get("scenario")))}</p> : null}
      {range ? (
        <p className="text-muted">
          Likely range {formatINRCompact(range[0])} – {formatINRCompact(range[1])}
        </p>
      ) : null}
    </div>
  );
}

/**
 * Actual balance solid, forecast dashed, likely range as a band, a "Today" marker and the
 * low point labelled. Colours come from the token palette.
 */
export function CashChart({
  data,
  today,
  lowPoint,
  height = 260,
  scenarioLabel,
}: {
  data: ChartPoint[];
  today: string;
  lowPoint?: { date: string; balance_paise: number } | null;
  height?: number;
  scenarioLabel?: string;
}) {
  const summary = lowPoint ? `Lowest projected balance ${formatINR(lowPoint.balance_paise)} on ${formatDate(lowPoint.date)}.` : "";
  return (
    <figure>
      <div style={{ height }} role="img" aria-label={`Cash balance chart. ${summary}`}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={data} margin={{ top: 16, right: 12, left: 0, bottom: 0 }}>
            <CartesianGrid stroke="var(--divider)" vertical={false} />
            <XAxis dataKey="date" tickFormatter={(d) => formatDate(d, "d MMM")} tick={{ fontSize: 11, fill: "var(--text-muted)" }} tickLine={false} axisLine={false} minTickGap={28} />
            <YAxis tickFormatter={(v) => formatINRCompact(v)} tick={{ fontSize: 11, fill: "var(--text-muted)" }} tickLine={false} axisLine={false} width={56} />
            <Tooltip content={<TooltipBody />} />
            <Area dataKey="range" stroke="none" fill="var(--green-100)" isAnimationActive={false} name="Likely range" />
            <Line dataKey="actual" stroke="var(--green-700)" strokeWidth={2.5} dot={false} isAnimationActive={false} name="Actual" connectNulls />
            <Line dataKey="forecast" stroke="var(--green-500)" strokeWidth={2.5} strokeDasharray="6 4" dot={false} isAnimationActive={false} name="Forecast" />
            {scenarioLabel ? (
              <Line dataKey="scenario" stroke="var(--danger-dot)" strokeWidth={2.5} dot={false} isAnimationActive={false} name={scenarioLabel} />
            ) : null}
            <ReferenceLine y={0} stroke="var(--border)" />
            <ReferenceLine x={today} stroke="var(--green-900)" strokeDasharray="3 3" label={{ value: "Today", position: "insideTopLeft", fontSize: 11, fill: "var(--green-900)" }} />
            {lowPoint ? (
              <ReferenceDot
                x={lowPoint.date}
                y={lowPoint.balance_paise}
                r={4}
                fill={lowPoint.balance_paise < 0 ? "var(--danger-dot)" : "var(--green-900)"}
                stroke="white"
                label={{ value: `Low ${formatINRCompact(lowPoint.balance_paise)}`, position: "bottom", fontSize: 11, fill: "var(--text)" }}
              />
            ) : null}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
        <span className="flex items-center gap-1.5">
          <span className="h-0.5 w-4 bg-green-700" aria-hidden /> Actual
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-0.5 w-4 border-t-2 border-dashed border-green-500" aria-hidden /> Forecast
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-2.5 w-4 rounded-sm bg-green-100" aria-hidden /> Likely range
        </span>
        {scenarioLabel ? (
          <span className="flex items-center gap-1.5">
            <span className="h-0.5 w-4 bg-danger-dot" aria-hidden /> {scenarioLabel}
          </span>
        ) : null}
      </figcaption>
    </figure>
  );
}
