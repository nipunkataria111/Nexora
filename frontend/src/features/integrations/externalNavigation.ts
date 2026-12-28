/** Leaves the app for another site (the identity provider's sign-in page). An object, so tests can spy on it. */
export const externalNavigation = {
  goTo(url: string): void {
    window.location.assign(url);
  },
};
