/** Links out of the app: the website and its documentation, and the Entra admin center. */

export const WEBSITE = "https://mailsafehouse.com";

/** A page of the documentation, e.g. ``docs("guide/people.html")``. */
export function docs(page: string): string {
  return `${WEBSITE}/${page}`;
}

/** The "Users and groups" page of an enterprise application in the Entra admin center. */
export function entraAppUsers(spObjectId: string, appId: string): string {
  return (
    "https://entra.microsoft.com/#view/Microsoft_AAD_IAM/ManagedAppMenuBlade/~/Users" +
    `/objectId/${encodeURIComponent(spObjectId)}/appId/${encodeURIComponent(appId)}`
  );
}
