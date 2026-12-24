import { expect, test } from 'vitest';
import { type Place, hashOf, placeIn } from './address';

test.each(['brand.md', 'tables/ga360-nordvpn.apps_data.x.md', 'notes/50% off #1 ü.md', 'a/b/c?d.txt'])('%s survives the address', (path) => {
  for (const tab of ['files', 'built'] as const) {
    const place: Place = { product: 'acme', tab, path };
    expect(placeIn(hashOf(place))).toEqual(place);
  }
});

test('each tab has its address; the status is the product’s own', () => {
  expect(hashOf({ product: 'acme', tab: 'status' })).toBe('#/products/acme');
  expect(hashOf({ product: 'acme', tab: 'versions' })).toBe('#/products/acme/versions');
  expect(hashOf({ product: 'acme', tab: 'files', path: 'billings/metrics.md' })).toBe('#/products/acme/files/billings/metrics.md');
  expect(placeIn('#/products/acme/versions')).toEqual({ product: 'acme', tab: 'versions' });
});

test('old links open the status; one that can’t be read opens the list', () => {
  expect(placeIn('#/products/acme')).toEqual({ product: 'acme', tab: 'status' });
  for (const hash of ['', '#/', '#/products/', '#/products/%E0%A4%A', '#/products/acme/nowhere', '#/other']) expect(placeIn(hash)).toBeNull();
});
