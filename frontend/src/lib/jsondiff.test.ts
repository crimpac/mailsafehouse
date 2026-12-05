import { describe, expect, it } from "vitest";
import { diffJson, flatten } from "./jsondiff";

describe("jsondiff", () => {
  it("flattens nested values and keys id-lists by id", () => {
    const f = flatten({ a: { b: 1 }, list: [1, 2], members: [{ id: "u1" }], empty: [] });
    expect([...f.entries()]).toEqual([
      ["a.b", "1"],
      ["empty", "[]"],
      ["list[0]", "1"],
      ["list[1]", "2"],
      ["members[id=u1].id", '"u1"'],
    ]);
  });
  it("reports added, removed and changed properties", () => {
    const before = { accountEnabled: true, name: "Bob", members: [{ id: "u1" }, { id: "u2" }] };
    const after = { accountEnabled: false, members: [{ id: "u0" }, { id: "u1" }, { id: "u2" }], mail: "x" };
    expect(diffJson(before, after)).toEqual([
      { path: "accountEnabled", kind: "changed", before: "true", after: "false" },
      { path: "mail", kind: "added", after: '"x"' },
      { path: "members[id=u0].id", kind: "added", after: '"u0"' },
      { path: "name", kind: "removed", before: '"Bob"' },
    ]);
  });
});
