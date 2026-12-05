import { type ComponentProps, type ReactNode, useId } from "react";
import { t } from "../i18n";

type FieldProps = ComponentProps<"input"> & {
  label: ReactNode;
  hint?: ReactNode;
  /** Shown after the user leaves the field invalid (see formA11y). */
  error?: string;
};

/** Labelled text input with hint above and an error shown on :user-invalid. */
export function Field({ label, hint, error, id, required, ...input }: FieldProps) {
  const auto = useId();
  const fieldId = id ?? auto;
  const hintId = hint ? `${fieldId}-hint` : undefined;
  const errorId = error ? `${fieldId}-error` : undefined;
  return (
    <div className="field">
      <label htmlFor={fieldId}>
        {label}
        {required && <span className="req" aria-hidden="true"> *</span>}
      </label>
      {hint && (
        <span id={hintId} className="hint">
          {hint}
        </span>
      )}
      <input
        id={fieldId}
        required={required}
        aria-describedby={hintId}
        data-error={errorId}
        {...input}
      />
      {error && (
        <div id={errorId} className="error-msg">
          <span role="img" aria-label={t("common.error", "Error")}>
            ⚠
          </span>{" "}
          {error}
        </div>
      )}
    </div>
  );
}

/** One-time code input: numeric keyboard and OS code autofill. */
export function CodeField(props: Omit<FieldProps, "type">) {
  return (
    <Field
      inputMode="numeric"
      autoComplete="one-time-code"
      pattern="\d{6}"
      maxLength={6}
      spellCheck={false}
      error={t("field.codeInvalid", "Enter the 6-digit code from your authenticator app.")}
      {...props}
      type="text"
    />
  );
}

/** Inline error block for a failed submit (announced: it follows a user action). */
export function FormError({ message }: { message: string | null }) {
  return (
    <div role="alert" className={message ? "form-error" : undefined}>
      {message}
    </div>
  );
}
