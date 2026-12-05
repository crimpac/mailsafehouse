/**
 * Translation catalogs stay complete and well-formed.
 *
 * en.json is generated from the code (`npm run i18n`); every other language
 * must have exactly the same ids, valid ICU syntax, the same markup tags
 * (they carry links and emphasis), and no placeholder English does not have.
 * A translation may leave out a placeholder where its grammar needs to
 * (e.g. to avoid gender agreement with a module's noun).
 */
import { type MessageFormatElement, parse, TYPE } from "@formatjs/icu-messageformat-parser";
import { describe, expect, it } from "vitest";
import en from "./en.json";
import es from "./es.json";
import fr from "./fr.json";

const CATALOGS: Record<string, Record<string, string>> = { es, fr };

function walk(els: MessageFormatElement[], args: Set<string>, tags: Set<string>, plurals: string[][]): void {
  for (const el of els) {
    switch (el.type) {
      case TYPE.argument:
      case TYPE.number:
      case TYPE.date:
      case TYPE.time:
        args.add(el.value);
        break;
      case TYPE.select:
      case TYPE.plural:
        args.add(el.value);
        if (el.type === TYPE.plural) plurals.push(Object.keys(el.options));
        for (const opt of Object.values(el.options)) walk(opt.value, args, tags, plurals);
        break;
      case TYPE.tag:
        tags.add(el.value);
        walk(el.children, args, tags, plurals);
        break;
    }
  }
}

function shape(message: string) {
  const args = new Set<string>();
  const tags = new Set<string>();
  const plurals: string[][] = [];
  walk(parse(message), args, tags, plurals);
  return { args, tags, plurals };
}

const english = en as Record<string, string>;

describe("English catalog", () => {
  it.each(Object.entries(english))("%s parses", (_id, message) => {
    expect(() => parse(message)).not.toThrow();
  });
});

describe.each(Object.entries(CATALOGS))("%s catalog", (_lang, catalog) => {
  it("has exactly the English ids", () => {
    const missing = Object.keys(english).filter((id) => !(id in catalog));
    const extra = Object.keys(catalog).filter((id) => !(id in english));
    expect({ missing, extra }).toEqual({ missing: [], extra: [] });
  });

  it.each(Object.entries(catalog))("%s matches English", (id, message) => {
    const source = english[id];
    if (source === undefined) return; // reported above
    expect(message.trim(), "empty translation").not.toBe("");
    // A plain ' starts an ICU escape; translations use ’.
    expect(message, "use ’ rather than '").not.toContain("'");
    const want = shape(source);
    const got = shape(message);
    expect([...got.tags].sort(), "markup tags").toEqual([...want.tags].sort());
    const unknown = [...got.args].filter((a) => !want.args.has(a));
    expect(unknown, "placeholders English does not have").toEqual([]);
    for (const forms of got.plurals) {
      expect(forms, "plural needs one and other").toEqual(expect.arrayContaining(["one", "other"]));
    }
  });
});
