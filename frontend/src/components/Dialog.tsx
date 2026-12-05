import { type ReactNode, useEffect, useId, useRef } from "react";
import { t } from "../i18n";

interface DialogProps {
  open: boolean;
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  /** "any" also closes on a click outside; use the default for forms. */
  closedBy?: "any" | "closerequest" | "none";
  wide?: boolean;
}

/**
 * Modal dialog on the native `<dialog>` element: the browser provides focus
 * containment, inert background, Esc to close and focus return.
 */
export function Dialog({ open, title, onClose, children, closedBy, wide }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const handle = () => onClose();
    dialog.addEventListener("close", handle);
    return () => dialog.removeEventListener("close", handle);
  }, [onClose]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      className={wide ? "wide" : undefined}
      {...({ closedby: closedBy } as object)}
    >
      <header className="dialog-head">
        <h1 id={titleId}>{title}</h1>
        <button type="button" className="icon-button" onClick={() => ref.current?.close()}>
          <span aria-hidden="true">✕</span>
          <span className="visually-hidden">{t("common.close", "Close")}</span>
        </button>
      </header>
      {open && children}
    </dialog>
  );
}
