import { describe, expect, it } from "vitest";
import { formatDate, formatINR, formatINRCompact, parseRupeesToPaise, relativeDue } from "./format";

describe("formatINR", () => {
  it("uses Indian digit grouping and converts paise", () => {
    expect(formatINR(15_000_000)).toBe("₹1,50,000");
    expect(formatINR(100)).toBe("₹1");
    expect(formatINR(0)).toBe("₹0");
  });
  it("shows paise only when present", () => {
    expect(formatINR(150_050)).toBe("₹1,500.50");
    expect(formatINR(100, { exact: true })).toBe("₹1.00");
  });
  it("handles negatives and missing values", () => {
    expect(formatINR(-250_000)).toBe("-₹2,500");
    expect(formatINR(null)).toBe("—");
    expect(formatINR(Number.NaN)).toBe("—");
  });
});

describe("formatINRCompact", () => {
  it("uses lakh and crore units", () => {
    expect(formatINRCompact(15_000_000)).toBe("₹1.5L");
    expect(formatINRCompact(20_000_000)).toBe("₹2L");
    expect(formatINRCompact(2_300_000_000)).toBe("₹2.3Cr");
    expect(formatINRCompact(23_000_000_000)).toBe("₹23Cr");
    expect(formatINRCompact(4_500_000)).toBe("₹45K");
    expect(formatINRCompact(-15_000_000)).toBe("-₹1.5L");
    expect(formatINRCompact(5_000)).toBe("₹50");
  });
});

describe("parseRupeesToPaise", () => {
  it("parses rupee text into integer paise", () => {
    expect(parseRupeesToPaise("1,50,000")).toBe(15_000_000);
    expect(parseRupeesToPaise("₹ 99.5")).toBe(9_950);
    expect(parseRupeesToPaise("12.05")).toBe(1_205);
  });
  it("rejects invalid input", () => {
    expect(parseRupeesToPaise("")).toBeNull();
    expect(parseRupeesToPaise("12.345")).toBeNull();
    expect(parseRupeesToPaise("-5")).toBeNull();
    expect(parseRupeesToPaise("abc")).toBeNull();
  });
});

describe("dates", () => {
  const today = new Date(2026, 11, 15);
  it("formats dates", () => {
    expect(formatDate("2026-12-15")).toBe("15 Dec 2026");
    expect(formatDate(null)).toBe("—");
    expect(formatDate("not-a-date")).toBe("—");
  });
  it("describes due dates relative to today", () => {
    expect(relativeDue("2026-12-15", today)).toBe("Due today");
    expect(relativeDue("2026-12-16", today)).toBe("Due tomorrow");
    expect(relativeDue("2026-12-20", today)).toBe("Due in 5 days");
    expect(relativeDue("2026-12-02", today)).toBe("Overdue 13d");
    expect(relativeDue(null, today)).toBe("No due date");
  });
});
