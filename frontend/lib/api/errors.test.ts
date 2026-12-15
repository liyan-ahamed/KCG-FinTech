import { describe, expect, it } from "vitest";
import { friendlyMessage } from "./errors";

describe("friendlyMessage", () => {
  it("maps statuses to recovery-oriented copy", () => {
    expect(friendlyMessage(0, null)).toMatch(/couldn't reach/);
    expect(friendlyMessage(503, "Razorpay is not configured")).toMatch(/Test Mode keys/);
    expect(friendlyMessage(409, "Invoice is already paid")).toBe("Invoice is already paid");
  });
  it("names the field for validation errors", () => {
    const detail = [{ loc: ["body", "due_date"], msg: "must not precede issue_date" }];
    expect(friendlyMessage(422, detail)).toBe("Please check this: due date: must not precede issue_date");
  });
});
