import { describe, expect, it } from "vitest";
import { describeCron, fromCron, toCron } from "./schedule";

describe("schedule", () => {
  it("round-trips presets", () => {
    for (const cron of ["30 22 * * *", "0 * * * *", "0 */6 * * *", "15 2 * * 1-5"]) {
      expect(toCron(fromCron(cron))).toBe(cron);
    }
  });
  it("describes", () => {
    expect(describeCron("5 2 * * *")).toBe("Daily at 2:05 AM");
    expect(describeCron("0 */4 * * *")).toBe("Every 4 hours");
    expect(describeCron("15 2 * * 1-5")).toBe("Cron: 15 2 * * 1-5");
  });
});
