import { describe, expect, it } from "vitest";
import { isHealthy } from "./health";

describe("health response", () => {
  it("requires both a successful response and an ok status", () => {
    expect(isHealthy(200, { status: "ok" })).toBe(true);
    expect(isHealthy(503, { status: "ok" })).toBe(false);
    expect(isHealthy(200, { status: "unavailable" })).toBe(false);
    expect(isHealthy(200, null)).toBe(false);
  });
});
