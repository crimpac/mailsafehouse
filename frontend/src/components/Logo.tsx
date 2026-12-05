import type { Branding } from "../lib/api";

/**
 * The brand logo, with the dark-mode variant shown when the page is dark
 * (styles.css switches on the effective colour scheme). Falls back to the
 * product name as text.
 */
export function Logo({ branding, className }: { branding: Branding; className?: string }) {
  if (!branding.logo_url) {
    return <span className={`wordmark ${className ?? ""}`}>{branding.product_name}</span>;
  }
  return (
    <span className={`logo ${className ?? ""}`}>
      <img
        src={branding.logo_url}
        alt={branding.product_name}
        className={branding.logo_dark_url ? "logo-light" : undefined}
      />
      {branding.logo_dark_url && (
        <img src={branding.logo_dark_url} alt={branding.product_name} className="logo-dark" />
      )}
    </span>
  );
}
