import { describe, expect, it } from "vitest";
import { mmss, reached, toAnnounce } from "./countdown";

const min = 60_000;

describe("mmss", () => {
  it("formats minutes and seconds, rounding up", () => {
    expect(mmss(30 * min)).toBe("30:00");
    expect(mmss(5 * min + 9_001)).toBe("5:10");
    expect(mmss(1)).toBe("0:01");
    expect(mmss(0)).toBe("0:00");
    expect(mmss(-5)).toBe("0:00");
  });
});

describe("toAnnounce", () => {
  it("announces each mark once, as it is reached", () => {
    const announced = new Set(reached(30 * min));
    expect(announced.size).toBe(0);
    expect(toAnnounce(10 * min + 1, announced)).toBeNull();
    expect(toAnnounce(10 * min, announced)).toBe(10);
    announced.add(10);
    expect(toAnnounce(9 * min, announced)).toBeNull();
    expect(toAnnounce(5 * min, announced)).toBe(5);
    announced.add(5);
    expect(toAnnounce(1 * min, announced)).toBe(1);
  });

  it("does not announce marks already passed when the page opened", () => {
    const announced = new Set(reached(4 * min));
    expect([...announced].sort()).toEqual([10, 5]);
    expect(toAnnounce(4 * min, announced)).toBeNull();
    expect(toAnnounce(1 * min, announced)).toBe(1);
  });

  it("gives one announcement, of the lowest, for marks passed together", () => {
    expect(toAnnounce(30_000, new Set([10]))).toBe(1);
  });

  it("is silent once the time is over", () => {
    expect(toAnnounce(0, new Set())).toBeNull();
  });
});
