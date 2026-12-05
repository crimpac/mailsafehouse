import { describe, expect, it } from "vitest";
import { cellText } from "./columns";

describe("cellText", () => {
  it("shows a day without a time as that day, whatever the time zone", () => {
    const text = cellText("2017-09-04", "datetime");
    expect(text).toContain("2017");
    expect(text).toMatch(/\b4\b/);
    expect(text).not.toMatch(/\d:\d\d/);
  });
  it("shows an instant with its time", () => {
    expect(cellText("2026-12-04T17:00:00Z", "datetime")).toMatch(/\d:\d\d/);
  });
});
