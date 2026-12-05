import { type InputHTMLAttributes, type ReactNode, useId } from "react";

type SwitchProps = Omit<InputHTMLAttributes<HTMLInputElement>, "type"> & {
  label: ReactNode;
  /** Visually hide the label (it stays the accessible name). */
  hideLabel?: boolean;
};

/**
 * On/off switch: a native checkbox with the HTML `switch` attribute
 * (polyfilled where unsupported), so it submits and reads like a checkbox.
 */
export function Switch({ label, hideLabel, id, ...input }: SwitchProps) {
  const auto = useId();
  const switchId = id ?? auto;
  return (
    <span className="switch">
      <input id={switchId} type="checkbox" {...({ switch: "" } as object)} {...input} />
      <label htmlFor={switchId} className={hideLabel ? "visually-hidden" : undefined}>
        {label}
      </label>
    </span>
  );
}
