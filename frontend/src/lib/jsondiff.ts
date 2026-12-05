/** Property-level comparison of two JSON documents (e.g. two versions of a directory object). */

export interface DiffLine {
  path: string;
  kind: "added" | "removed" | "changed";
  before?: string;
  after?: string;
}

type Obj = Record<string, unknown>;

const isObj = (v: unknown): v is Obj => v !== null && typeof v === "object" && !Array.isArray(v);

/**
 * Flatten to `path -> JSON value` leaves. Arrays whose entries all have an
 * `id` are keyed by it (`members[id=…]`), so adding one member is one change,
 * not a shift of every later index.
 */
export function flatten(value: unknown, prefix = "", out = new Map<string, string>()): Map<string, string> {
  if (Array.isArray(value)) {
    if (value.length === 0) out.set(prefix || "(root)", "[]");
    const byId = value.length > 0 && value.every((x) => isObj(x) && typeof x.id === "string");
    value.forEach((x, i) => flatten(x, `${prefix}[${byId ? `id=${(x as Obj).id}` : i}]`, out));
  } else if (isObj(value)) {
    const keys = Object.keys(value);
    if (keys.length === 0) out.set(prefix || "(root)", "{}");
    for (const k of keys.sort()) flatten(value[k], prefix ? `${prefix}.${k}` : k, out);
  } else {
    out.set(prefix || "(root)", JSON.stringify(value));
  }
  return out;
}

export function diffJson(before: unknown, after: unknown): DiffLine[] {
  const a = flatten(before);
  const b = flatten(after);
  const lines: DiffLine[] = [];
  for (const [path, v] of a) {
    if (!b.has(path)) lines.push({ path, kind: "removed", before: v });
    else if (b.get(path) !== v) lines.push({ path, kind: "changed", before: v, after: b.get(path) });
  }
  for (const [path, v] of b) if (!a.has(path)) lines.push({ path, kind: "added", after: v });
  return lines.sort((x, y) => x.path.localeCompare(y.path));
}
