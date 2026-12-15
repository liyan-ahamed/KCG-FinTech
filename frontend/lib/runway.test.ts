import { describe, expect, it } from "vitest";
import { computeRunway, runwayLabel } from "./runway";

const series = (values: number[]) =>
  values.map((closing_paise, i) => ({
    date: `2026-12-${String(15 + i).padStart(2, "0")}`,
    closing_paise,
  }));

describe("computeRunway", () => {
  it("counts days until the balance first drops below zero", () => {
    const runway = computeRunway(series([500, 300, 100, -50, 200]));
    expect(runway.days).toBe(3);
    expect(runway.beyondHorizon).toBe(false);
    expect(runway.shortageDate).toBe("2026-12-18");
    expect(runway.lowPoint).toEqual({ date: "2026-12-18", balance_paise: -50 });
    expect(runwayLabel(runway)).toBe("3");
  });
  it("reports the whole horizon when cash never runs out", () => {
    const runway = computeRunway(series([500, 400, 450]));
    expect(runway.days).toBe(2);
    expect(runway.beyondHorizon).toBe(true);
    expect(runway.percent).toBe(100);
    expect(runwayLabel(runway)).toBe("2+");
  });
  it("respects a minimum balance", () => {
    expect(computeRunway(series([500, 400, 300]), 450).days).toBe(1);
  });
  it("handles an empty projection", () => {
    expect(computeRunway([]).days).toBe(0);
  });
});
