// What of the business-context page is open, as the address after the `#`:
// #/products/<product>[/versions | /files[/<path>] | /built[/<path>]]; anything else is the list of products.

const TABS = ['versions', 'files', 'built'] as const;

/** `files` is the team's text, `built` what Claude reads: the two views of the Files tab. */
export type Place = { product: string; tab: 'status' | (typeof TABS)[number]; path?: string };

export function placeIn(hash: string): Place | null {
  const [root, section, ...rest] = hash.split('/');
  if (root !== '#' || section !== 'products') return null;
  let steps: string[];
  try {
    steps = rest.map(decodeURIComponent);
  } catch {
    return null; // not an address this page made
  }
  const [product, name, ...path] = steps;
  if (!product) return null;
  if (name === undefined) return { product, tab: 'status' };
  const tab = TABS.find((known) => known === name);
  if (!tab) return null;
  return path.length ? { product, tab, path: path.join('/') } : { product, tab };
}

export function hashOf({ product, tab, path }: Place): string {
  const steps = ['products', product, ...(tab === 'status' ? [] : [tab]), ...(path ? path.split('/') : [])];
  return `#/${steps.map(encodeURIComponent).join('/')}`;
}

/** Opens a place: the page follows its address. */
export const go = (place: Place) => {
  window.location.hash = hashOf(place);
};
