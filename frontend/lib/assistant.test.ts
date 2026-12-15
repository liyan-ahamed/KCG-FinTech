import { describe, expect, it } from "vitest";
import { detectIntent, parseAmount, parseWhen } from "./assistant";

describe("assistant parsing", () => {
  it("detects intents", () => {
    expect(detectIntent("Who owes me the most?")).toBe("owes_most");
    expect(detectIntent("Can I afford a ₹5L machine next month?")).toBe("afford");
    expect(detectIntent("How many days of cash do I have?")).toBe("runway");
    expect(detectIntent("What's overdue?")).toBe("overdue");
    expect(detectIntent("What do I have to pay this week?")).toBe("due_soon");
    expect(detectIntent("hello")).toBe("help");
  });
  it("parses Indian amounts", () => {
    expect(parseAmount("a ₹5L machine")).toBe(5_00_000_00);
    expect(parseAmount("1.2 crore")).toBe(1_20_00_000_00);
    expect(parseAmount("₹75,000")).toBe(75_000_00);
    expect(parseAmount("50k")).toBe(50_000_00);
    expect(parseAmount("nothing")).toBeNull();
  });
  it("parses timing", () => {
    const today = new Date(2026, 11, 15);
    expect(parseWhen("next month", today)).toBe("2027-01-01");
    expect(parseWhen("in 10 days", today)).toBe("2026-12-25");
    expect(parseWhen("whenever", today)).toBe("2026-12-22");
  });
});
