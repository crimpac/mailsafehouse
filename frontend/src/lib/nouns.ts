/**
 * What each module calls its protected objects ("mailboxes"), translated.
 *
 * The server sends English nouns. Built-in modules get translated ones here;
 * an unknown module falls back to the server's English. Messages put the
 * noun in a placeholder, so translators may reword around it (or drop it)
 * where grammar needs agreement.
 */
import { locale, t } from "../i18n";

export interface Noun {
  /** Plural, for labels: "mailboxes". */
  plural: string;
  /** A count with its noun: "1 mailbox", "3 mailboxes". */
  count: (n: number) => string;
}

export function nounFor(moduleId: string | null | undefined, english?: readonly string[] | null): Noun {
  switch (moduleId) {
    case "exchange":
      return {
        plural: t("noun.exchange", "mailboxes"),
        count: (n) => t("noun.exchange.count", "{n, plural, one {# mailbox} other {# mailboxes}}", { n }),
      };
    case "onedrive":
      return {
        plural: t("noun.onedrive", "drives"),
        count: (n) => t("noun.onedrive.count", "{n, plural, one {# drive} other {# drives}}", { n }),
      };
    case "entra":
      return {
        plural: t("noun.entra", "categories"),
        count: (n) => t("noun.entra.count", "{n, plural, one {# category} other {# categories}}", { n }),
      };
  }
  if (english && english.length >= 2) {
    const [one, other] = english as [string, string];
    const fmt = new Intl.NumberFormat(locale());
    return { plural: other, count: (n) => `${fmt.format(n)} ${n === 1 ? one : other}` };
  }
  return {
    plural: t("noun.object", "objects"),
    count: (n) => t("noun.object.count", "{n, plural, one {# object} other {# objects}}", { n }),
  };
}
