import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { Icon, type IconName } from "../components/Icon";
import { Logo } from "../components/Logo";
import { TasksIndicator } from "../components/Tasks";
import { api, setCsrfToken } from "../lib/api";
import { ROLE_LABELS, hasRole, useApp } from "../lib/app";
import { Link, headingWantsFocus, navigate, usePath } from "../lib/router";
import { type ThemeChoice, setStoredTheme, storedTheme } from "../lib/theme";
import { BETA_LANGUAGES, LANGUAGES, PSEUDO, setStoredLanguage, storedLanguage, t, tx } from "../i18n";

interface NavItem {
  to: string;
  label: string;
  icon: IconName;
  admin?: boolean;
}

// Built when this module loads, which is after the language is chosen.

const NAV: { heading?: string; items: NavItem[] }[] = [
  {
    items: [
      { to: "/", label: t("nav.overview", "Overview"), icon: "overview" },
      { to: "/browse", label: t("nav.browse", "Browse backups"), icon: "browse" },
      { to: "/jobs", label: t("nav.jobs", "Jobs"), icon: "jobs" },
      { to: "/modules", label: t("nav.modules", "Modules"), icon: "modules" },
      { to: "/alerts", label: t("nav.alerts", "Alerts"), icon: "alerts" },
    ],
  },
  {
    heading: t("nav.administration", "Administration"),
    items: [
      { to: "/setup/tenant", label: t("nav.tenant", "Microsoft 365 tenant"), icon: "tenant", admin: true },
      { to: "/settings/storage", label: t("nav.storage", "Backup storage"), icon: "storage", admin: true },
      { to: "/settings/retention", label: t("nav.retention", "Retention"), icon: "retention", admin: true },
      { to: "/settings/notifications", label: t("nav.notifications", "Notifications"), icon: "notifications", admin: true },
      { to: "/users", label: t("nav.users", "Users"), icon: "users", admin: true },
      { to: "/settings/sign-in", label: t("nav.signIn", "Sign-in"), icon: "signIn", admin: true },
      { to: "/settings/branding", label: t("nav.branding", "Branding"), icon: "branding", admin: true },
    ],
  },
  { items: [{ to: "/about", label: t("nav.about", "About"), icon: "about" }] },
];

function ThemeSelect() {
  const { branding } = useApp();
  const [choice, setChoice] = useState<ThemeChoice | "default">(storedTheme() ?? "default");
  return (
    <label className="header-select theme-select">
      <span>{t("shell.theme", "Theme")}</span>
      <select
        value={choice}
        onChange={(e) => {
          const v = e.target.value as ThemeChoice | "default";
          setChoice(v);
          setStoredTheme(v === "default" ? null : v, branding.default_theme);
        }}
      >
        <option value="default">{t("shell.orgDefault", "Organization default")}</option>
        <option value="system">{t("shell.themeSystem", "Follow system")}</option>
        <option value="light">{t("shell.themeLight", "Light")}</option>
        <option value="dark">{t("shell.themeDark", "Dark")}</option>
      </select>
    </label>
  );
}

/** Language choice, remembered on this browser; changing it reloads the page. */
export function LanguageSelect() {
  const stored = storedLanguage();
  return (
    <label className="header-select lang-select">
      <span>{t("shell.language", "Language")}</span>
      <select
        value={stored ?? "default"}
        onChange={(e) => setStoredLanguage(e.target.value === "default" ? null : e.target.value)}
      >
        <option value="default">{t("shell.orgDefault", "Organization default")}</option>
        {LANGUAGES.map((l) => (
          // Language names stay in their own language, so people can find theirs.
          <option key={l.code} value={l.code} lang={l.code}>
            {BETA_LANGUAGES.includes(l.code) ? t("shell.languageBeta", "{name} (beta)", { name: l.name }) : l.name}
          </option>
        ))}
        {stored === PSEUDO && <option value={PSEUDO}>Pseudo</option>}
      </select>
    </label>
  );
}

/** Up to two initials of a name, for the account button. */
function initials(name: string): string {
  const words = name.replace(/@.*$/, "").split(/[\s._-]+/).filter(Boolean);
  const first = words[0] ?? "?";
  const last = words.length > 1 ? (words[words.length - 1] ?? "") : "";
  return (last ? first.slice(0, 1) + last.slice(0, 1) : first.slice(0, 2)).toUpperCase();
}

/** Wide screens: who is signed in, language, theme and Sign out, behind one button. */
function AccountMenu({ onSignOut }: { onSignOut: () => void }) {
  const { session } = useApp();
  const panelId = useId();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  // Place the panel under the button, right-aligned, never off screen.
  useEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;
    const onToggle = (e: Event) => {
      if ((e as ToggleEvent).newState !== "open") return;
      const b = buttonRef.current?.getBoundingClientRect();
      if (!b) return;
      const vw = document.documentElement.clientWidth;
      panel.style.top = `${b.bottom + 6}px`;
      panel.style.right = `${Math.max(8, vw - b.right)}px`;
    };
    panel.addEventListener("toggle", onToggle);
    return () => panel.removeEventListener("toggle", onToggle);
  }, []);
  if (!session) return null;
  const name = session.display_name || session.username;
  return (
    <div className="wide-only">
      <button
        ref={buttonRef}
        type="button"
        className="account-button"
        aria-label={t("shell.account", "Account: {name}", { name })}
        {...({ popovertarget: panelId } as object)}
      >
        <span className="avatar" aria-hidden="true">
          {initials(name)}
        </span>
        <span className="account-name">{name}</span>
        <Icon name="chevronDown" size={16} />
      </button>
      <div
        ref={panelRef}
        id={panelId}
        className="account-panel"
        role="dialog"
        aria-label={t("shell.accountTitle", "Account")}
        {...({ popover: "auto" } as object)}
      >
        <div className="account-who">
          <strong>{name}</strong>
          {session.display_name && <span className="muted">{session.username}</span>}
          <span className="badge">{ROLE_LABELS[session.role]}</span>
        </div>
        <LanguageSelect />
        <ThemeSelect />
        <button type="button" className="button secondary small" onClick={onSignOut}>
          <Icon name="signOut" size={16} />
          {t("shell.signOut", "Sign out")}
        </button>
      </div>
    </div>
  );
}

/** Signed-in layout: header, navigation and the break-glass banner. */
export function Shell({ children }: { children: ReactNode }) {
  const { branding, session, setSession } = useApp();
  const path = usePath();
  // On narrow screens the navigation is behind a Menu button.
  const [menuOpen, setMenuOpen] = useState(false);
  useEffect(() => setMenuOpen(false), [path]);
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setMenuOpen(false);
        document.getElementById("menu-button")?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [menuOpen]);
  if (!session) return null;

  const signOut = async () => {
    await api.post("/auth/logout").catch(() => undefined);
    setCsrfToken(null);
    setSession(null);
    navigate("/login", { replace: true });
  };

  return (
    <div className="shell">
      <a href="#main" className="skip-link">
        {t("shell.skip", "Skip to content")}
      </a>
      <header className="topbar">
        <Link to="/" className="brand">
          <Logo branding={branding} />
        </Link>
        <div className="topbar-user">
          <TasksIndicator />
          <AccountMenu onSignOut={signOut} />
          <button
            id="menu-button"
            type="button"
            className="button secondary small menu-button"
            aria-expanded={menuOpen}
            aria-controls="sidebar"
            onClick={() => setMenuOpen((o) => !o)}
          >
            {t("shell.menu", "Menu")}
          </button>
        </div>
      </header>
      {session.break_glass && (
        <p className="breakglass-banner">
          {tx(
            "shell.breakGlass",
            "<strong>Break-glass session.</strong> Use it only for the emergency at hand; it ends after 30 minutes idle and every action is audited.",
            { strong: (c) => <strong>{c}</strong> },
          )}
        </p>
      )}
      <nav id="sidebar" className={`sidebar${menuOpen ? " open" : ""}`} aria-label={t("shell.mainNav", "Main")}>
        {NAV.map((group, gi) => {
          const items = group.items.filter((i) => !i.admin || hasRole(session));
          if (!items.length) return null;
          return (
            <div key={gi} className="nav-group">
              {group.heading && <h2>{group.heading}</h2>}
              <ul>
                {items.map((i) => (
                  <li key={i.to}>
                    <Link to={i.to} aria-current={path === i.to ? "page" : undefined}>
                      <Icon name={i.icon} />
                      <span>{i.label}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}
        <div className="account narrow-only">
          <span className="who">
            <span>{session.display_name || session.username}</span>
            <span className="badge">{ROLE_LABELS[session.role]}</span>
          </span>
          <LanguageSelect />
          <ThemeSelect />
          <button type="button" className="button secondary small" onClick={signOut}>
            {t("shell.signOut", "Sign out")}
          </button>
        </div>
      </nav>
      <main id="main" className="content" tabIndex={-1}>
        {children}
      </main>
    </div>
  );
}

/** Page heading plus optional intro, setting the document title. */
export function PageHeader({ title, children }: { title: string; children?: ReactNode }) {
  const { branding } = useApp();
  const path = usePath();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    document.title = `${title} · ${branding.product_name}`;
  }, [title, branding.product_name]);
  // After moving to another page, focus its heading: screen readers announce
  // the new page, and keyboard users continue from the top of it.
  useEffect(() => {
    if (headingWantsFocus(path)) heading.current?.focus({ preventScroll: true });
  }, [path]);
  return (
    <header className="page-head">
      <h1 ref={heading} tabIndex={-1}>
        {title}
      </h1>
      {children && <div className="muted">{children}</div>}
    </header>
  );
}

/** Shown when a signed-in user opens a page their role cannot use. */
export function NotAllowed() {
  return (
    <>
      <PageHeader title={t("shell.notAvailable", "Not available")} />
      <p>{t("shell.notAvailable.body", "Your role does not include this page. Ask an administrator if you need access.")}</p>
    </>
  );
}
