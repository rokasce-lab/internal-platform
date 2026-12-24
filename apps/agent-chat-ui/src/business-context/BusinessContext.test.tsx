import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, test, vi } from 'vitest';
import * as leaving from '../leaveFor';
import { BusinessContext } from './BusinessContext';
import { FAILED, READY, SESSION, fakeApi } from './testing';

const leaveFor = vi.spyOn(leaving, 'leaveFor').mockImplementation(() => {}); // it leaves the page, which jsdom can't

const NOT_SIGNED_IN = { status: 401, body: { detail: 'Not signed in.' } };

beforeEach(() => {
  leaveFor.mockClear();
  window.history.replaceState(null, '', '/business-context/');
});

test('signed out, it goes to internal-platform’s sign-in', async () => {
  fakeApi({ 'GET /session': NOT_SIGNED_IN });
  render(<BusinessContext />);

  await waitFor(() => expect(leaveFor.mock.calls).toEqual([['/login?next=%2Fbusiness-context%2F']]));
});

test('signing in comes back to the file a link names', async () => {
  window.location.hash = '#/products/acme/files/brand.md';
  fakeApi({ 'GET /session': NOT_SIGNED_IN });
  render(<BusinessContext />);

  await waitFor(() => expect(leaveFor.mock.calls).toEqual([['/login?next=%2Fbusiness-context%2F%23%2Fproducts%2Facme%2Ffiles%2Fbrand.md']]));
});

test('someone who isn’t an admin is told so, and isn’t sent to sign in again', async () => {
  fakeApi({ 'GET /session': { status: 403, body: { detail: "eve@nordsec.com isn't a business-context admin." } } });
  render(<BusinessContext />);

  expect(await screen.findByText('No access')).toBeInTheDocument();
  expect(screen.getByText(/eve@nordsec\.com isn't a business-context admin/)).toBeInTheDocument();
  expect(leaveFor).not.toHaveBeenCalled();
});

test('an unreachable service says so', async () => {
  fakeApi({ 'GET /session': { status: 502, body: { detail: "Can't reach business-context-service." } } });
  render(<BusinessContext />);

  expect(await screen.findByText('Something went wrong')).toBeInTheDocument();
  expect(leaveFor).not.toHaveBeenCalled();
});

test('an admin sees every product with its build state', async () => {
  fakeApi({
    'GET /session': { body: SESSION },
    'GET /products': { body: { products: ['acme', 'beta'] } },
    'GET /products/acme/status': { body: READY },
    'GET /products/beta/status': { body: FAILED },
  });
  render(<BusinessContext />);

  expect(await screen.findByRole('link', { name: 'acme' })).toHaveAttribute('href', '#/products/acme');
  expect(await screen.findByText('failed')).toBeInTheDocument();
  expect(screen.getByText('ready')).toBeInTheDocument();
});

test('the filter narrows the list', async () => {
  fakeApi({
    'GET /session': { body: SESSION },
    'GET /products': { body: { products: ['acme', 'beta'] } },
    'GET /products/acme/status': { body: READY },
    'GET /products/beta/status': { body: READY },
  });
  render(<BusinessContext />);
  await screen.findByRole('link', { name: 'beta' });
  await userEvent.type(screen.getByLabelText('Filter products'), 'ac');

  expect(screen.getByRole('link', { name: 'acme' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'beta' })).not.toBeInTheDocument();
});

test('a session that ends while browsing goes to sign-in', async () => {
  fakeApi({ 'GET /session': { body: SESSION }, 'GET /products': NOT_SIGNED_IN });
  render(<BusinessContext />);

  await waitFor(() => expect(leaveFor.mock.calls).toEqual([['/login?next=%2Fbusiness-context%2F']]));
});

test('a new product is an upload under a new name, then its page opens', async () => {
  const calls = fakeApi({
    'GET /session': { body: SESSION },
    'GET /products': { body: { products: [] } },
    'PUT /products/newprod': { status: 202, body: { products: ['newprod'], skipped: {} } },
    'GET /products/newprod/status': { body: { state: 'building', reason: '', built_at: null } },
    'GET /products/newprod/versions': { body: { versions: [] } },
  });
  render(<BusinessContext />);
  await userEvent.click(await screen.findByRole('button', { name: 'New product' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.type(within(dialog).getByLabelText('Name'), 'newprod');
  await userEvent.upload(within(dialog).getByLabelText('Files'), new File(['Hi.'], 'brand.md'));
  await userEvent.click(within(dialog).getByRole('button', { name: 'Upload' }));

  await waitFor(() => expect(window.location.hash).toBe('#/products/newprod'));
  expect(calls.some((call) => call.method === 'PUT' && call.path === '/products/newprod')).toBe(true);
});

test('a new product can’t take the name of one that exists', async () => {
  const calls = fakeApi({ 'GET /session': { body: SESSION }, 'GET /products': { body: { products: ['acme'] } }, 'GET /products/acme/status': { body: READY } });
  render(<BusinessContext />);
  await screen.findByRole('link', { name: 'acme' });
  await userEvent.click(screen.getByRole('button', { name: 'New product' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.type(within(dialog).getByLabelText('Name'), 'acme');
  await userEvent.upload(within(dialog).getByLabelText('Files'), new File(['Hi.'], 'brand.md'));

  expect(within(dialog).getByText(/acme already exists/)).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: 'Upload' })).toBeDisabled();
  expect(calls.some((call) => call.method === 'PUT')).toBe(false);
});
