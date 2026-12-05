import { describe, expect, it } from "vitest";
import { contrastRatio, parseHex, readableOn } from "./color";

describe("color", () => {
  it("parses hex", () => {
    expect(parseHex("#2563EB")).toEqual([37, 99, 235]);
    expect(parseHex("blue")).toBeNull();
  });
  it("computes WCAG contrast", () => {
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 5);
    expect(contrastRatio("#777777", "#777777")).toBeCloseTo(1, 5);
  });
  it("picks readable text", () => {
    expect(readableOn("#2563eb")).toBe("#ffffff");
    expect(readableOn("#fde047")).toBe("#000000");
    expect(readableOn("#0d9488")).toBe("#000000");
  });
});
