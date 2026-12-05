# Object view and translation

Planned, not built yet. Two related goals: show backed-up directory objects in
a way people can read, and keep the UI ready to be translated later.

## Readable object view

Today, opening an Entra ID object in Browse shows its raw JSON. That stays,
as a tab, along with **Download JSON**. The default becomes a **Details** tab:

```text
Ada Lovelace                                   [Enabled]  User
ada@contoso.com · created Jun 23, 2025

[ Details | Raw JSON ]        Version: Dec 2, 2026 12:05 (current) ▾   Compare with ▾

Identity        Display name     Ada Lovelace
                Sign-in name     ada@contoso.com
                Email            ada.lovelace@contoso.com
                Aliases          smtp:… (3)
Account         Enabled          No
                Created          Jun 23, 2025, 3:10 PM
                Password changed Nov 4, 2026
Organization    Job title        —
                Manager          Charles Babbage  →
Licenses        Microsoft 365 Business Premium
Memberships     Finance, Engineering (2 groups)  →

[ ] Show empty fields                     ID 5f1e2d3c-…  (copy)
                                          [Download JSON]  [Close]
```

- **Sections and labels** come from the module. Each item type declares
  which fields to show, grouped into sections, each with a label and a
  *format*. The UI renders them. Formats: text, yes/no, date/time, list,
  e-mail, reference to another object (opens it), license (a SKU ID shown
  with its product name, from the backed-up subscriptions), GUID (monospace,
  copyable).
- **Empty fields** (null, empty lists) are hidden, with a "Show empty fields"
  switch.
- **Unmapped fields** still appear, under "Other", labelled with the
  property name made readable (`onPremisesDomainName` → "On premises domain
  name"). New Graph properties are never hidden.
- **Compare** becomes a field-level table: label, before, after, with only
  changed fields by default. The JSON diff moves to the Raw JSON tab.
- The header shows the name, the main identifier, and a status badge
  (Enabled/Disabled, Deleted at …).
- Every Entra ID type gets a map: users, groups, administrative units, app
  registrations, enterprise apps, directory roles, Conditional Access
  policies (conditions and grant controls in readable form), tenant
  policies, organization and domains.

SDK sketch (labels are message keys with an English default, see below):

```python
FieldSpec(path="accountEnabled", label=T("entra.user.accountEnabled", "Enabled"),
          section="account", format="bool")
```

## Ready for translation

Adding a language means adding a catalog file, not changing code. The web
UI is translated into Spanish (neutral Latin American, formal *usted*) and
French (France, formal *vous*); both are marked beta until a native speaker
has reviewed them. How to work with the catalogs is in {doc}`../development`.

**Frontend** (done)

- All user-visible text goes through `t()` / `tx()` (`src/i18n`), FormatJS
  `react-intl` with ICU MessageFormat: plurals and placeholders are done by
  the catalog, not by code.
- No sentences built from pieces (`"removes " + n + " version" + (n === 1 ? "" : "s")`):
  word order and plural rules differ by language. Use one message with
  placeholders.
- No English text inside components that the catalog cannot reach, such as
  labels built from data or mapping tables in code. Keep them as keys.
- Dates, times, numbers, sizes and relative times use `Intl` with the
  user's locale (already the case for dates and numbers).
- Layout uses logical CSS properties (`margin-inline-start`,
  `text-align: start`) so right-to-left languages work. Most of the CSS
  already does. Icons that imply direction (arrows) flip in RTL.
- Room for longer text. German is often 30% longer than English, so no
  fixed-width buttons or labels.
- `<html lang>` and `dir` follow the chosen language.

**Backend** (next: until then, API errors, run errors, alert subjects,
module names, settings and item types are shown in English)

- The API returns **codes and parameters**, with English text as a
  fallback, for anything shown to users: errors
  (`{"code": "retention.busy", "params": {...}, "message": "..."}`), run
  phases (already codes), alert types, validation messages. The UI
  translates the code. Today most API errors are English sentences: they
  move to codes as each area is touched.
- Modules give message keys with English defaults for display names, nouns
  (`object_noun`), item type labels, setting titles and field labels.
- Emails (alerts, reports) are rendered on the server in the organization's
  language, a setting next to branding.
- Data from Microsoft 365 (names, subjects, property values) is never
  translated.

**Language choice**: an organization default (Branding), and a per-user
override next to the theme switcher. Falls back to the browser's language,
then English.
