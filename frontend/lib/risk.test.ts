import { describe, expect, it } from "vitest";
import { assessRisk, averageDaysLate } from "./risk";

const today = new Date(2026, 11, 15);
const open = {
  status: "issued",
  payment_status: "unpaid",
  dispute_status: "none",
  outstanding_paise: 100_000,
  total_paise: 100_000,
};

describe("assessRisk", () => {
  it("ignores paid, draft and void invoices", () => {
    expect(assessRisk({ ...open, due_date: "2026-12-01", payment_status: "paid" }, {}, today)).toBeNull();
    expect(assessRisk({ ...open, due_date: "2026-12-01", status: "draft" }, {}, today)).toBeNull();
  });
  it("rates a long-overdue, disputed invoice as high with reasons", () => {
    const risk = assessRisk({ ...open, due_date: "2026-11-01", dispute_status: "open" }, {}, today);
    expect(risk?.level).toBe("high");
    expect(risk?.days_late).toBe(44);
    expect(risk?.reasons[0].text).toContain("44 days past due");
  });
  it("uses the customer's history for invoices not yet due", () => {
    const risk = assessRisk(
      { ...open, due_date: "2026-12-30" },
      { average_days_late: 20, outstanding_paise: 200_000, overdue_paise: 120_000 },
      today,
    );
    expect(risk?.level).toBe("high");
    expect(risk?.days_late).toBe(20);
  });
  it("rates a fresh invoice from a punctual customer as low", () => {
    const risk = assessRisk({ ...open, due_date: "2026-12-30" }, { average_days_late: 0 }, today);
    expect(risk?.level).toBe("low");
    expect(risk?.reasons[0].text).toMatch(/No late-payment signals/);
  });
});

describe("averageDaysLate", () => {
  it("averages lateness and treats early payment as on time", () => {
    expect(
      averageDaysLate([
        { due_date: "2026-11-01", paid_at: "2026-11-11" },
        { due_date: "2026-11-01", paid_at: "2026-10-25" },
        { due_date: null, paid_at: "2026-10-25" },
      ]),
    ).toBe(5);
    expect(averageDaysLate([])).toBeNull();
  });
});
