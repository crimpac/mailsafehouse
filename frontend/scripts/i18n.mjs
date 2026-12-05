#!/usr/bin/env node
/**
 * Extract messages from t("id", "text") / tx("id", "text") calls into
 * src/locales/en.json, and build the test pseudo-language en-XA.
 *
 *   node scripts/i18n.mjs          write en.json and en-XA.json
 *   node scripts/i18n.mjs --check  fail if en.json is out of date
 *
 * Every call must use string literals for the id and the English text, so
 * that nothing escapes extraction.
 */
import { execFileSync } from "node:child_process";
import { readdirSync, readFileSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const SRC = join(ROOT, "src");
const LOCALES = join(SRC, "locales");

function files(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = join(dir, e.name);
    if (e.isDirectory()) return e.name === "locales" ? [] : files(p);
    return /\.(ts|tsx)$/.test(e.name) && !/\.test\./.test(e.name) && !p.endsWith("i18n/index.ts") ? [p] : [];
  });
}

const CALL = /\btx?\(/g;
const LITERAL = /^\btx?\(\s*"((?:[^"\\]|\\.)+)",\s*("(?:[^"\\]|\\.)*")/;

export function extract() {
  const messages = {};
  const problems = [];
  for (const file of files(SRC)) {
    const text = readFileSync(file, "utf8");
    for (const m of text.matchAll(CALL)) {
      const before = text[m.index - 1];
      if (before && /[\w.$]/.test(before)) continue; // foo.t( or xt(
      const at = text.slice(m.index);
      const line = text.slice(0, m.index).split("\n").length;
      const where = `${relative(ROOT, file)}:${line}`;
      const lit = LITERAL.exec(at);
      if (!lit) {
        problems.push(`${where}: t()/tx() needs a literal id and English text`);
        continue;
      }
      const id = lit[1];
      const msg = JSON.parse(lit[2]);
      if (!/^[a-z][a-zA-Z0-9]*(\.[a-zA-Z0-9_]+)+$/.test(id)) problems.push(`${where}: bad id "${id}"`);
      if (id in messages && messages[id] !== msg) problems.push(`${where}: id "${id}" used with different text`);
      messages[id] = msg;
    }
  }
  const sorted = Object.fromEntries(Object.keys(messages).sort().map((k) => [k, messages[k]]));
  return { messages: sorted, problems };
}

function main() {
  const check = process.argv.includes("--check");
  const { messages, problems } = extract();
  if (problems.length) {
    console.error(problems.join("\n"));
    process.exit(1);
  }
  const json = JSON.stringify(messages, null, 2) + "\n";
  const enPath = join(LOCALES, "en.json");
  if (check) {
    if (readFileSync(enPath, "utf8") !== json) {
      console.error("src/locales/en.json is out of date: run npm run i18n");
      process.exit(1);
    }
    return;
  }
  writeFileSync(enPath, json);
  // Pseudo-language for testing: compiled to AST by the formatjs CLI.
  const tmp = mkdtempSync(join(tmpdir(), "i18n-"));
  const src = join(tmp, "en.json");
  writeFileSync(src, json);
  execFileSync(
    join(ROOT, "node_modules/.bin/formatjs"),
    ["compile", src, "--format", "simple", "--ast", "--pseudo-locale", "en-XA", "--out-file", join(LOCALES, "en-XA.json")],
    { stdio: "inherit" },
  );
  console.log(`${Object.keys(messages).length} messages`);
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) main();
