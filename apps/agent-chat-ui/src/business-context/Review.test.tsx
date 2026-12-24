import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import * as leaving from '../leaveFor';
import { BusinessContext } from './BusinessContext';
import { type Answer, READY, SESSION, VERSIONS, fakeApi } from './testing';

beforeEach(() => void vi.spyOn(leaving, 'leaveFor').mockImplementation(() => {}));
afterEach(() => vi.restoreAllMocks());

const page = (text: string) => ({ text, kind: 'page', by: 'ana@nordsec.com' });
const git = (text: string) => ({ text, kind: 'pipeline', by: 'nord-projects/acme@main' });
const button = (name: string) => screen.findByRole('button', { name });
const dialog = async () => within(await screen.findByRole('dialog'));

/** acme with brand.md edited from "USD." to "USD. Mine." and its review open; `store.files` is what the service has. */
async function review(answers: Answer[], more: object = {}) {
  const store: { files: Record<string, object> } = { files: { 'brand.md': page('USD.'), 'git.md': git('G.'), ...more } };
  window.location.hash = '#/products/acme/files/brand.md';
  const calls = fakeApi({
    'GET /session': { body: SESSION },
    'GET /products/acme/status': { body: READY },
    'GET /products/acme/versions': { body: { versions: VERSIONS } },
    'GET /products/acme/text': () => ({ body: { version: 'v', files: store.files } }),
    'POST /products/acme/text': () => answers.shift()!,
    'GET /products/acme': { body: { product: 'acme', version: 'v', files: {}, tables: [] } },
  });
  render(<BusinessContext />);
  await userEvent.type(await screen.findByRole('textbox', { name: 'brand.md' }), ' Mine.');
  await userEvent.click(await button('Review'));
  return { store, saves: () => calls.filter((call) => call.method === 'POST').map((call) => call.body), calls };
}

test('the review shows what changes, and saving sends it', async () => {
  const { store, saves, calls } = await review([{ status: 202, body: { version: 'v2' } }]);
  const box = await dialog();
  expect(box.getByText('- USD.')).toBeInTheDocument();
  expect(box.getByText('+ USD. Mine.')).toBeInTheDocument();
  const asked = (path: string) => calls.filter((call) => call.path === path && call.method === 'GET').length;
  const [text, status] = [asked('/products/acme/text'), asked('/products/acme/status')];
  store.files = { ...store.files, 'brand.md': page('USD. Mine.') };
  await userEvent.click(box.getByRole('button', { name: 'Save 1 file' }));

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(saves()).toEqual([{ edits: { 'brand.md': { was: 'USD.', now: 'USD. Mine.' } } }]);
  expect(await screen.findByText('Saved, building')).toBeInTheDocument();
  expect(screen.queryByText(/unsaved/)).not.toBeInTheDocument();
  await waitFor(() => expect([asked('/products/acme/text') > text, asked('/products/acme/status') > status]).toEqual([true, true]));
  expect(screen.getByRole('textbox', { name: 'brand.md' })).toHaveValue('USD. Mine.');
});

test('the saved text shows at once, before the service is asked again', async () => {
  const { store } = await review([{ status: 202, body: { version: 'v2' } }]);
  expect(store.files['brand.md']).toEqual(page('USD.')); // the next load still says the old text
  await userEvent.click((await dialog()).getByRole('button', { name: 'Save 1 file' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.queryByText(/unsaved/)).not.toBeInTheDocument();
});

test('a clash shows both texts; keeping mine saves over the other one', async () => {
  const { store, saves } = await review([{ status: 409, body: { detail: 'changed meanwhile: brand.md', changed: ['brand.md'] } }, { status: 202, body: { version: 'v3' } }]);
  store.files = { ...store.files, 'brand.md': page('EUR.') };
  await userEvent.click((await dialog()).getByRole('button', { name: 'Save 1 file' }));

  const box = await dialog();
  expect(await box.findByText('Saved meanwhile')).toBeInTheDocument();
  expect(box.getByText('Yours')).toBeInTheDocument();
  expect(box.getByText('+ EUR.')).toBeInTheDocument();
  expect(box.getByText('+ USD. Mine.')).toBeInTheDocument();
  expect(box.getByRole('button', { name: 'Save 1 file' })).toBeDisabled();
  await userEvent.click(box.getByRole('button', { name: 'Keep mine' }));
  await userEvent.click(box.getByRole('button', { name: 'Save 1 file' }));

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(saves()[1]).toEqual({ edits: { 'brand.md': { was: 'EUR.', now: 'USD. Mine.' } } });
});

test('using the saved one drops the edit, and with none left the review closes', async () => {
  const { store } = await review([{ status: 409, body: { detail: 'changed meanwhile: brand.md', changed: ['brand.md'] } }]);
  store.files = { ...store.files, 'brand.md': page('EUR.') };
  await userEvent.click((await dialog()).getByRole('button', { name: 'Save 1 file' }));
  await userEvent.click(await (await dialog()).findByRole('button', { name: 'Use the saved one' }));

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByRole('textbox', { name: 'brand.md' })).toHaveValue('EUR.');
  expect(screen.queryByText(/unsaved/)).not.toBeInTheDocument();
});

test('a file deleted meanwhile is a clash too', async () => {
  const { store } = await review([{ status: 409, body: { detail: 'changed meanwhile: brand.md', changed: ['brand.md'] } }]);
  store.files = { 'git.md': git('G.') };
  await userEvent.click((await dialog()).getByRole('button', { name: 'Save 1 file' }));

  expect(await (await dialog()).findByText('The file was deleted.')).toBeInTheDocument();
});

test('a pipeline’s takeover blocks the save, says why and leaves the text to copy', async () => {
  const why = 'uploaded via GitLab (nord-projects/acme@main): change it there';
  const { store } = await review([{ status: 422, body: { detail: 'nothing saved', skipped: { 'brand.md': why } } }]);
  store.files = { 'brand.md': git('USD.') };
  await userEvent.click((await dialog()).getByRole('button', { name: 'Save 1 file' }));

  const box = await dialog();
  expect(await box.findByText(`nothing saved (brand.md: ${why})`)).toBeInTheDocument();
  expect(await box.findByText('Uploaded via GitLab meanwhile, so it can’t be saved here. Your whole text is still in the file: copy it there, then discard it.')).toBeInTheDocument();
  expect(box.getByText('+ USD. Mine.')).toBeInTheDocument();
  expect(box.getByRole('button', { name: 'Save 1 file' })).toBeDisabled();
  await userEvent.click(box.getByRole('button', { name: 'Discard brand.md' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});

test('signed out, the edits stay and the page says how to go on', async () => {
  const { saves } = await review([{ status: 401, body: { detail: 'Not signed in.' } }, { status: 202, body: { version: 'v2' } }]);
  await userEvent.click((await dialog()).getByRole('button', { name: 'Save 1 file' }));

  const box = await dialog();
  expect(await box.findByText('You’re signed out. Sign in in another tab, then save again.')).toBeInTheDocument();
  expect(box.getByRole('link', { name: 'Sign in' })).toHaveAttribute('target', '_blank');
  expect(leaving.leaveFor).not.toHaveBeenCalled();
  await userEvent.click(box.getByRole('button', { name: 'Save 1 file' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(saves()).toHaveLength(2);
});

test('a hiccup shows its message and the edits stay', async () => {
  await review([{ status: 502, body: { detail: 'The service didn’t answer.' } }]);
  await userEvent.click((await dialog()).getByRole('button', { name: 'Save 1 file' }));

  expect(await (await dialog()).findByText('The service didn’t answer.')).toBeInTheDocument();
  await userEvent.click((await dialog()).getByRole('button', { name: 'Close' }));
  expect(screen.getByRole('textbox', { name: 'brand.md' })).toHaveValue('USD. Mine.');
});

test('a save whose answer got lost is found out by the next load', async () => {
  const { store } = await review([{ status: 502, body: { detail: 'The service didn’t answer.' } }]);
  store.files = { ...store.files, 'brand.md': page('USD. Mine.') };
  await userEvent.click((await dialog()).getByRole('button', { name: 'Save 1 file' }));
  await userEvent.click(await (await dialog()).findByRole('button', { name: 'Close' }));
  await userEvent.click(await screen.findByRole('tab', { name: 'Versions' }));
  await userEvent.click(await screen.findByRole('tab', { name: 'Files' }));

  await waitFor(() => expect(screen.queryByText(/unsaved/)).not.toBeInTheDocument());
});

test('deleting an open file saves, and goes back to the list of files', async () => {
  const { store, saves } = await review([{ status: 202, body: { version: 'v2' } }]);
  await userEvent.click((await dialog()).getByRole('button', { name: 'Close' }));
  await userEvent.click(await button('Undo changes'));
  await userEvent.click(await screen.findByRole('link', { name: /^git\.md/ }));
  await userEvent.click(await button('Delete file'));
  await userEvent.click(await button('Review'));
  const box = await dialog();
  expect(box.getByText('Deleted when you save.')).toBeInTheDocument();
  expect(box.getByText('Still in GitLab? The next push brings it back.')).toBeInTheDocument();
  store.files = { 'brand.md': page('USD.') };
  await userEvent.click(box.getByRole('button', { name: 'Save 1 file' }));

  await waitFor(() => expect(window.location.hash).toBe('#/products/acme/files'));
  expect(saves()).toEqual([{ edits: { 'git.md': { was: 'G.', now: null } } }]);
});

test('what is typed while a save is on its way stays, to be saved next', async () => {
  const { store, saves, calls } = await review([{ status: 202, body: { version: 'v2' } }, { status: 202, body: { version: 'v3' } }]);
  const answer = globalThis.fetch;
  let arrive = () => {};
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const response = await answer(url, init);
    if (init.method === 'POST') await new Promise<void>((done) => (arrive = done));
    return response;
  });
  await userEvent.click((await dialog()).getByRole('button', { name: 'Save 1 file' }));
  await waitFor(() => expect(saves()).toHaveLength(1));
  window.location.hash = '#/products/acme/versions'; // the browser's Back: no dialog stops that
  await screen.findByRole('tab', { name: 'Versions', selected: true });
  await userEvent.click(screen.getByRole('tab', { name: 'Files' }));
  await userEvent.type(await screen.findByRole('textbox', { name: 'brand.md' }), ' More.');
  store.files = { ...store.files, 'brand.md': page('USD. Mine.') };
  const loads = () => calls.filter((call) => call.method === 'GET' && call.path === '/products/acme/text').length;
  const before = loads();
  arrive();

  await waitFor(() => expect(loads()).toBeGreaterThan(before)); // it is saved: the text loads again
  expect(screen.getByRole('textbox', { name: 'brand.md' })).toHaveValue('USD. Mine. More.');
  expect(screen.getByText('1 unsaved')).toBeInTheDocument();
  await userEvent.click(await button('Review'));
  await userEvent.click((await dialog()).getByRole('button', { name: 'Save 1 file' }));
  await waitFor(() => expect(saves()).toHaveLength(2));
  expect(saves()[1]).toEqual({ edits: { 'brand.md': { was: 'USD. Mine.', now: 'USD. Mine. More.' } } });
  arrive();
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});
