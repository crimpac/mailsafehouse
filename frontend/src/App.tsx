import { useCallback, useEffect, useState } from "react";
import { ToastProvider } from "./components/Toasts";
import {
  api,
  ApiError,
  type Branding,
  type SessionInfo,
  type SignInOptions,
  setCsrfToken,
} from "./lib/api";
import { AppContext, hasRole } from "./lib/app";
import { navigate, usePath } from "./lib/router";
import { applyBranding } from "./lib/theme";
import { AboutPage } from "./pages/About";
import { AlertsPage } from "./pages/Alerts";
import { BrandingSettingsPage } from "./pages/BrandingSettings";
import { BrowsePage } from "./pages/Browse";
import { ConnectTenantPage } from "./pages/ConnectTenant";
import { JobsPage } from "./pages/Jobs";
import { LoginPage } from "./pages/Login";
import { ModulesPage } from "./pages/Modules";
import { NotificationsPage } from "./pages/Notifications";
import { OverviewPage } from "./pages/Overview";
import { RetentionPage } from "./pages/Retention";
import { SetupPage } from "./pages/Setup";
import { SetupWizardPage } from "./pages/SetupWizard";
import { NotAllowed, PageHeader, Shell } from "./pages/Shell";
import { SignInSettingsPage } from "./pages/SignInSettings";
import { StoragePage } from "./pages/Storage";
import { UsersPage } from "./pages/Users";
import { t } from "./i18n";

const ADMIN_PAGES: Record<string, () => React.JSX.Element> = {
  "/setup/wizard": SetupWizardPage,
  "/setup/tenant": ConnectTenantPage,
  "/settings/storage": StoragePage,
  "/settings/retention": RetentionPage,
  "/settings/notifications": NotificationsPage,
  "/users": UsersPage,
  "/settings/sign-in": SignInSettingsPage,
  "/settings/branding": BrandingSettingsPage,
};
const PAGES: Record<string, () => React.JSX.Element> = {
  "/": OverviewPage,
  "/modules": ModulesPage,
  "/jobs": JobsPage,
  "/browse": BrowsePage,
  "/alerts": AlertsPage,
  "/about": AboutPage,
};

function NotFound() {
  return (
    <>
      <PageHeader title={t("app.notFound", "Page not found")} />
      <p>{t("app.notFound.body", "There is nothing at this address.")}</p>
    </>
  );
}

export function App({ initialBranding }: { initialBranding: Branding }) {
  const [branding, setBrandingState] = useState(initialBranding);
  const [session, setSession] = useState<SessionInfo | null | undefined>(undefined);
  const [options, setOptions] = useState<SignInOptions | null>(null);
  const [fatal, setFatal] = useState(false);
  const path = usePath();

  const setBranding = useCallback((b: Branding) => {
    setBrandingState(b);
    applyBranding(b);
  }, []);

  const loadOptions = useCallback(async () => {
    const o = await api.get<SignInOptions>("/auth/options");
    setOptions(o);
    return o;
  }, []);

  // Who is signed in? Otherwise: first-run setup or the sign-in page.
  useEffect(() => {
    api
      .get<SessionInfo>("/auth/session")
      .then((s) => {
        setCsrfToken(s.csrf_token);
        setSession(s);
      })
      .catch((err) => {
        if (!(err instanceof ApiError) || err.status !== 401) setFatal(true);
        setSession(null);
      });
  }, []);

  useEffect(() => {
    if (session !== null) return;
    loadOptions().then(
      (o) => {
        setFatal(false);
        const target = o.bootstrap_required ? "/setup" : "/login";
        if (location.pathname !== target) navigate(target + location.search, { replace: true });
      },
      () => setFatal(true),
    );
  }, [session, loadOptions]);

  useEffect(() => {
    if (session && (path === "/login" || path === "/setup")) navigate("/", { replace: true });
  }, [session, path]);

  const ctx = {
    branding,
    setBranding,
    session: session ?? null,
    setSession,
  };

  let page: React.ReactNode = null;
  if (session === null && options) {
    page =
      path === "/setup" ? (
        <SetupPage onComplete={() => void loadOptions()} />
      ) : (
        <LoginPage options={options} />
      );
  } else if (session) {
    const Admin = ADMIN_PAGES[path];
    const Page = PAGES[path];
    page = (
      <Shell>
        {Admin ? hasRole(session) ? <Admin /> : <NotAllowed /> : Page ? <Page /> : <NotFound />}
      </Shell>
    );
  }

  return (
    <AppContext.Provider value={ctx}>
      <ToastProvider>
        {page ??
          (fatal ? (
            <p className="loading" role="alert">
              {t("app.unreachable", "The server cannot be reached. Reload the page to try again.")}
            </p>
          ) : (
            <p className="loading">{t("common.loading", "Loading…")}</p>
          ))}
      </ToastProvider>
    </AppContext.Provider>
  );
}
