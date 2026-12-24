import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { BusinessContext } from './BusinessContext';
import { BUILT, READY, SESSION, VERSIONS, fakeApi, gunzip, tarEntries } from './testing';
import { POLL_MS } from './useStatus';

afterEach(() => vi.useRealTimers());

const BUILDING = { state: 'building', reason: '', built_at: null };

const ACME = {
  'GET /session': { body: SESSION },
  'GET /products/acme/status': { body: READY },
  'GET /products/acme/versions': { body: { versions: VERSIONS } },
  'GET /products/acme': { body: BUILT },
};

test('a version rolls back only after confirming', async () => {
  window.location.hash = '#/products/acme';
  const calls = fakeApi({
    ...ACME,
    'POST /products/acme/versions/20261217T090000Z-0000/rollback': { body: { ...VERSIONS[1], id: '20261217T110000Z-0000', current: true } },
  });
  render(<BusinessContext />);
  await userEvent.click(await screen.findByRole('tab', { name: 'Versions' }));
  const offered = await screen.findAllByRole('button', { name: 'Roll back' });

  expect(offered).toHaveLength(1); // not the current one, not one whose build didn't pass
  await userEvent.click(offered[0]);
  expect(calls.some((call) => call.method === 'POST')).toBe(false);
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Roll back' }));
  await waitFor(() => expect(calls.some((call) => call.method === 'POST')).toBe(true));
});

test('deleting a product asks first, then goes back to the list', async () => {
  window.location.hash = '#/products/acme';
  const calls = fakeApi({ ...ACME, 'DELETE /products/acme': { status: 204 }, 'GET /products': { body: { products: [] } } });
  render(<BusinessContext />);
  await userEvent.click(await screen.findByRole('button', { name: 'Delete product' }));

  expect(calls.some((call) => call.method === 'DELETE')).toBe(false);
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(window.location.hash).toBe('#/'));
  expect(calls.some((call) => call.method === 'DELETE')).toBe(true);
  expect(await screen.findByText(/No products yet/)).toBeInTheDocument();
});

test('files uploaded to a product go as a tar.gz, and what the service skipped is shown', async () => {
  window.location.hash = '#/products/acme';
  const calls = fakeApi({ ...ACME, 'PUT /products/acme': { status: 202, body: { products: ['acme'], skipped: { '.DS_Store': 'not text' } } } });
  render(<BusinessContext />);
  await userEvent.click(await screen.findByRole('button', { name: 'Upload files' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.upload(within(dialog).getByLabelText('Files'), [new File(['Amounts are USD.'], 'brand.md'), new File(['x'], '.DS_Store')]);
  await userEvent.click(within(dialog).getByRole('button', { name: 'Upload' }));

  await waitFor(() => expect(calls.find((call) => call.method === 'PUT')).toBeDefined());
  const put = calls.find((call) => call.method === 'PUT')!;
  expect(put.headers['content-type']).toBe('application/gzip');
  expect(tarEntries(await gunzip(put.raw as Uint8Array<ArrayBuffer>)).map((entry) => [entry.path, entry.text])).toEqual([
    ['brand.md', 'Amounts are USD.'],
    ['.DS_Store', 'x'],
  ]);
  expect(await screen.findByText(/\.DS_Store: not text/)).toBeInTheDocument();
});

test('an upload the service refuses says why, and the dialog stays open', async () => {
  window.location.hash = '#/products/acme';
  fakeApi({ ...ACME, 'PUT /products/acme': { status: 422, body: { detail: 'nothing taken', skipped: { 'logo.png': 'not text' } } } });
  render(<BusinessContext />);
  await userEvent.click(await screen.findByRole('button', { name: 'Upload files' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.upload(within(dialog).getByLabelText('Files'), new File(['x'], 'logo.png'));
  await userEvent.click(within(dialog).getByRole('button', { name: 'Upload' }));

  expect(await within(dialog).findByText(/nothing taken.*logo\.png: not text/)).toBeInTheDocument();
});

test('cancelling an upload forgets the files picked', async () => {
  window.location.hash = '#/products/acme';
  fakeApi(ACME);
  render(<BusinessContext />);
  await userEvent.click(await screen.findByRole('button', { name: 'Upload files' }));
  await userEvent.upload(within(await screen.findByRole('dialog')).getByLabelText('Files'), new File(['x'], 'brand.md'));
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  await userEvent.click(screen.getByRole('button', { name: 'Upload files' }));
  const dialog = await screen.findByRole('dialog');

  expect(within(dialog).getByText('0 files chosen')).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: 'Upload' })).toBeDisabled();
});

test('the open tab is in the address, both ways', async () => {
  window.location.hash = '#/products/acme';
  fakeApi(ACME);
  render(<BusinessContext />);
  await userEvent.click(await screen.findByRole('tab', { name: 'Versions' }));
  await waitFor(() => expect(window.location.hash).toBe('#/products/acme/versions'));
  expect(await screen.findByRole('button', { name: 'Roll back' })).toBeInTheDocument();

  window.location.hash = '#/products/acme';
  await waitFor(() => expect(screen.getByRole('tab', { name: 'Status' })).toHaveAttribute('aria-selected', 'true'));
});

test('a link to a tab opens it', async () => {
  window.location.hash = '#/products/acme/versions';
  fakeApi(ACME);
  render(<BusinessContext />);

  expect(await screen.findByRole('tab', { name: 'Versions' })).toHaveAttribute('aria-selected', 'true');
});

test('a build is followed until it is done, through a hiccup, and the versions load again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  window.location.hash = '#/products/acme/versions';
  const answers = [{ body: BUILDING }, { status: 502, body: { detail: 'a hiccup' } }, { body: BUILDING }, { body: READY }];
  const calls = fakeApi({ ...ACME, 'GET /products/acme/status': () => (answers.length > 1 ? answers.shift()! : answers[0]) });
  const asked = (path: string) => calls.filter((call) => call.path === path).length;
  render(<BusinessContext />);
  expect(await screen.findByText('building')).toBeInTheDocument();
  await waitFor(() => expect(asked('/products/acme/versions')).toBe(1));

  for (let n = 0; n < 3; n++) await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
  expect(await screen.findByText('ready')).toBeInTheDocument();
  await waitFor(() => expect(asked('/products/acme/versions')).toBe(2));

  const before = asked('/products/acme/status');
  await act(() => vi.advanceTimersByTimeAsync(3 * POLL_MS));
  expect(asked('/products/acme/status')).toBe(before);
});

test('an upload leaves the open tab open', async () => {
  window.location.hash = '#/products/acme/versions';
  fakeApi({ ...ACME, 'PUT /products/acme': { status: 202, body: { products: ['acme'], skipped: {} } } });
  render(<BusinessContext />);
  await userEvent.click(await screen.findByRole('button', { name: 'Upload files' }));
  const dialog = await screen.findByRole('dialog');
  await userEvent.upload(within(dialog).getByLabelText('Files'), new File(['Hi.'], 'brand.md'));
  await userEvent.click(within(dialog).getByRole('button', { name: 'Upload' }));

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByRole('tab', { name: 'Versions' })).toHaveAttribute('aria-selected', 'true');
});
