/**
 * Toast notifications for non-critical results ("Saved").
 *
 * Each toast is a `popover="manual"` element in one named region, announced
 * with `ariaNotify()` or a live region. Errors stay until dismissed; success
 * messages leave after a few seconds unless focus is inside them. Toasts
 * raised while a modal dialog is open wait until it closes.
 */
import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { t } from "../i18n";

type Kind = "success" | "error";
interface Toast {
  id: number;
  kind: Kind;
  message: string;
}

const ToastContext = createContext<(message: string, kind?: Kind) => void>(() => {});

/** Returns `toast(message, kind)`. */
export function useToast() {
  return useContext(ToastContext);
}

function announce(text: string, liveRegion: HTMLElement | null): void {
  const doc = document as Document & { ariaNotify?: (t: string) => void };
  if (typeof doc.ariaNotify === "function") doc.ariaNotify(text);
  else if (liveRegion) {
    liveRegion.textContent = "";
    window.setTimeout(() => (liveRegion.textContent = text), 50);
  }
}

function ToastItem({ toast, index, onDismiss }: { toast: Toast; index: number; onDismiss: (id: number) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.showPopover?.();
    if (toast.kind === "error") return;
    const timer = window.setInterval(() => {
      if (!el.contains(document.activeElement)) onDismiss(toast.id);
    }, 6000);
    return () => window.clearInterval(timer);
  }, [toast, onDismiss]);

  return (
    <div
      ref={ref}
      {...({ popover: "manual" } as object)}
      className={`toast toast-${toast.kind}`}
      style={{ "--i": index } as React.CSSProperties}
    >
      <span aria-hidden="true">{toast.kind === "error" ? "⚠" : "✓"}</span>
      <p>{toast.message}</p>
      <button type="button" className="icon-button" onClick={() => onDismiss(toast.id)}>
        <span aria-hidden="true">✕</span>
        <span className="visually-hidden">{t("toast.dismiss", "Dismiss")}</span>
      </button>
    </div>
  );
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const live = useRef<HTMLDivElement>(null);
  const nextId = useRef(1);

  const dismiss = useCallback((id: number) => {
    setToasts((ts) => {
      const i = ts.findIndex((t) => t.id === id);
      // Keep keyboard users in the region: focus the next toast's close button.
      const active = document.activeElement;
      if (active?.closest(".toast")) {
        window.setTimeout(() => {
          const buttons = document.querySelectorAll<HTMLButtonElement>(".toast button");
          (buttons[i] ?? buttons[i - 1])?.focus();
        });
      }
      return ts.filter((t) => t.id !== id);
    });
  }, []);

  const push = useCallback((message: string, kind: Kind = "success") => {
    const show = () => {
      setToasts((ts) => [...ts.slice(-3), { id: nextId.current++, kind, message }]);
      announce(kind === "error" ? t("toast.errorAnnounce", "Error: {message}", { message }) : message, live.current);
    };
    const modal = document.querySelector("dialog:modal");
    if (modal) modal.addEventListener("close", show, { once: true });
    else show();
  }, []);

  return (
    <ToastContext.Provider value={push}>
      {children}
      <section role="region" aria-label={t("toast.region", "Notifications")} className="toast-region">
        <div ref={live} aria-live="polite" className="visually-hidden" />
        {toasts.map((t, i) => (
          <ToastItem key={t.id} toast={t} index={toasts.length - 1 - i} onDismiss={dismiss} />
        ))}
      </section>
    </ToastContext.Provider>
  );
}
