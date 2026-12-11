import { type ReactNode, useEffect, useId, useRef, useState } from "react";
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
  const closeRef = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  // The content is rendered once the dialog is open, so an autoFocus inside
  // it takes effect (focus() on an element of a closed dialog does nothing).
  const [shown, setShown] = useState(false);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
    setShown(open);
  }, [open]);

  // Nothing asked for focus: start at the first field rather than at Close.
  useEffect(() => {
    if (!shown || document.activeElement !== closeRef.current) return;
    ref.current?.querySelector<HTMLElement>(".dialog-body :is(input, select, textarea):not([disabled], [type=hidden])")?.focus();
  }, [shown]);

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
        <button ref={closeRef} type="button" className="icon-button" onClick={() => ref.current?.close()}>
          <span aria-hidden="true">✕</span>
          <span className="visually-hidden">{t("common.close", "Close")}</span>
        </button>
      </header>
      <div className="dialog-body">{open && shown && children}</div>
    </dialog>
  );
}
