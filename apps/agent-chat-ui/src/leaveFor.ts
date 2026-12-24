/** Loads another page. In a file of its own so that tests can stand in for it. */
export const leaveFor = (href: string) => window.location.assign(href);
