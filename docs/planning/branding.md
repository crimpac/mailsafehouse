# Branding

*Settings → Branding* (admins) changes how the app presents itself. The
sign-in page shows the branding too, so the API serves it without sign-in.

| Setting          | Used in                                             |
|------------------|-----------------------------------------------------|
| Product name     | Header, page titles, emails, authenticator app label |
| Tagline          | Sign-in page                                        |
| Primary colour   | Buttons, links, focus rings (`#rrggbb`)             |
| Accent colour    | Highlights and charts (`#rrggbb`)                   |
| Default theme    | Light, dark or follow the system                    |
| Logo             | Header and sign-in page; optional separate dark-mode logo |
| Favicon          | Browser tab                                         |
| Sign-in message  | Shown on the sign-in page (e.g. acceptable-use notice) |
| Support email/URL| UI footer and emails                                |
| Email footer     | Appended to every notification email               |

Images: PNG, JPEG, WebP, ICO or SVG, up to 512 KiB, stored in the database
(so every API container serves the same file). SVGs containing scripts,
event handlers or external links are refused, and all images are served
with a sandboxing Content-Security-Policy.

The UI checks colour contrast and adjusts text colour on buttons so a light
or dark brand colour stays readable.
