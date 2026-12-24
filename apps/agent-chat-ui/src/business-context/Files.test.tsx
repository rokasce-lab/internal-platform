import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { BusinessContext } from './BusinessContext';
import * as leaving from '../leaveFor';
import { BUILT, FAILED, READY, SESSION, TEXT, VERSIONS, fakeApi } from './testing';

beforeEach(() => void vi.spyOn(leaving, 'leaveFor').mockImplementation(() => {})); // it leaves the page, which jsdom can't
afterEach(() => vi.restoreAllMocks());

const ACME = {
  'GET /session': { body: SESSION },
  'GET /products/acme/status': { body: READY },
  'GET /products/acme/versions': { body: { versions: VERSIONS } },
  'GET /products/acme': { body: BUILT },
  'GET /products/acme/text': { body: TEXT },
};

const file = (name: string) => screen.findByRole('link', { name: new RegExp(`^${name}`) });
const folder = (name: string) => screen.findByRole('button', { name: new RegExp(`^${name}`) });

test('a folder opens, then a file: only that file shows, and the address names it', async () => {
  window.location.hash = '#/products/acme';
  const costs = { 'costs/a.md': { text: 'Spend.', kind: 'page', by: 'ana@nordsec.com' } }; // a lone folder starts open
  fakeApi({ ...ACME, 'GET /products/acme/text': { body: { ...TEXT, files: { ...TEXT.files, ...costs } } } });
  render(<BusinessContext />);
  await userEvent.click(await screen.findByRole('tab', { name: 'Files' }));

  expect(await folder('billings')).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByRole('link', { name: /^metrics\.md/ })).not.toBeInTheDocument();
  await userEvent.click(await folder('billings'));
  await userEvent.click(await file('metrics\\.md'));

  expect(await screen.findByText('Billings = SUM(amount).')).toBeInTheDocument();
  expect(window.location.hash).toBe('#/products/acme/files/billings/metrics.md');
  expect(await file('metrics\\.md')).toHaveAttribute('aria-current', 'true');
  expect(screen.queryByText('Amounts are USD.')).not.toBeInTheDocument();
});

test('a file from GitLab says so at the top and can’t be edited', async () => {
  window.location.hash = '#/products/acme/files/billings/metrics.md';
  fakeApi(ACME);
  render(<BusinessContext />);

  expect(await screen.findByText('Uploaded via GitLab, can’t be edited here')).toBeInTheDocument();
  expect(screen.getByText('Sent by nord-projects/acme@main. Change it there; the next push updates it here.')).toBeInTheDocument();
  expect(screen.queryByRole('textbox', { name: 'billings/metrics.md' })).not.toBeInTheDocument();
});

test.each([
  ['', 'Change it in its repo; the next push updates it here.'],
  ['PUSH_TOKEN_ACME', 'Sent with PUSH_TOKEN_ACME. Change it in its repo; the next push updates it here.'], // a token names no repo
])('a GitLab file whose repo isn’t known (sent by “%s”) says where to change it all the same', async (by, says) => {
  window.location.hash = '#/products/acme/files/old.md';
  fakeApi({ ...ACME, 'GET /products/acme/text': { body: { version: 'v', files: { 'old.md': { text: 'Old.', kind: 'pipeline', by } } } } });
  render(<BusinessContext />);

  expect(await screen.findByText(says)).toBeInTheDocument();
});

test('the tree marks GitLab’s files once, on the folder when all of it is', async () => {
  window.location.hash = '#/products/acme/files/billings/metrics.md';
  fakeApi(ACME);
  render(<BusinessContext />);

  expect(await folder('billings')).toHaveTextContent('GitLab');
  expect(await file('metrics\\.md')).not.toHaveTextContent('GitLab');
  expect(await file('brand\\.md')).not.toHaveTextContent('GitLab');
});

test('a search finds a file by what it says', async () => {
  window.location.hash = '#/products/acme/files';
  fakeApi(ACME);
  render(<BusinessContext />);
  const search = await screen.findByRole('textbox', { name: 'Search files' });
  await userEvent.type(search, 'sum(AMOUNT)');

  expect(await file('metrics\\.md')).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /^brand\.md/ })).not.toBeInTheDocument();
  await userEvent.type(search, ' nowhere');
  expect(await screen.findByText('No files match.')).toBeInTheDocument();
});

test('what Claude reads is the last passing build', async () => {
  window.location.hash = '#/products/acme/files';
  fakeApi(ACME);
  render(<BusinessContext />);
  await userEvent.click(await screen.findByRole('tab', { name: 'What Claude reads' }));
  await userEvent.click(await folder('billings')); // the product's own folder is open: it is the only one
  await userEvent.click(await file('README\\.md'));

  expect(await screen.findByText('Payments and refunds.')).toBeInTheDocument();
  expect(window.location.hash).toBe('#/products/acme/built/acme/billings/README.md');
});

test('with no passing build only What Claude reads says so', async () => {
  window.location.hash = '#/products/acme/built';
  fakeApi({ ...ACME, 'GET /products/acme/status': { body: FAILED }, 'GET /products/acme': { status: 503, body: { detail: 'no layout' } } });
  render(<BusinessContext />);

  expect(await screen.findByText('No build has passed yet')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('tab', { name: 'Team’s text' }));
  expect(await file('brand\\.md')).toBeInTheDocument();
});

test('a link to a file that isn’t there says so', async () => {
  window.location.hash = '#/products/acme/files/gone.md';
  fakeApi(ACME);
  render(<BusinessContext />);

  expect(await screen.findByText('No file gone.md.')).toBeInTheDocument();
});

test('a product with no text says so', async () => {
  window.location.hash = '#/products/acme/files';
  fakeApi({ ...ACME, 'GET /products/acme/text': { body: { version: 'v', files: {} } } });
  render(<BusinessContext />);

  await waitFor(() => expect(screen.getByText('No text yet.')).toBeInTheDocument());
});

const page = (text: string) => ({ text, kind: 'page', by: 'ana@nordsec.com' });
const git = (text: string) => ({ text, kind: 'pipeline', by: 'nord-projects/acme@main' });
const withText = (files: object) => ({ ...ACME, 'GET /products/acme/text': { body: { version: 'v', files } } });
const click = async (name: string) => userEvent.click(await screen.findByRole('button', { name }));
const editor = (path: string) => screen.findByRole<HTMLTextAreaElement>('textbox', { name: path });

function open(hash: string, routes: Parameters<typeof fakeApi>[0] = ACME) {
  window.location.hash = hash;
  const calls = fakeApi(routes);
  render(<BusinessContext />);
  return calls;
}

describe('editing', () => {
  test('what you typed stays through other files and tabs, until undone', async () => {
    open('#/products/acme/files/brand.md');
    await userEvent.type(await editor('brand.md'), ' And EUR.');
    expect(await screen.findByText('1 unsaved')).toBeInTheDocument();
    expect(await file('brand\\.md')).toHaveTextContent('edited');

    await userEvent.click(await file('metrics\\.md')); // its folder is open, being the only one
    await userEvent.click(await screen.findByRole('tab', { name: 'Versions' }));
    await userEvent.click(await screen.findByRole('tab', { name: 'Files' }));
    expect(window.location.hash).toBe('#/products/acme/files/billings/metrics.md');
    await userEvent.click(await file('brand\\.md'));
    expect((await editor('brand.md')).value).toBe('Amounts are USD. And EUR.');

    await click('Undo changes');
    expect((await editor('brand.md')).value).toBe('Amounts are USD.');
    expect(screen.queryByText('1 unsaved')).not.toBeInTheDocument();
  });

  test('a new file starts empty, marked new, and deleting it leaves nothing', async () => {
    open('#/products/acme/files/billings/metrics.md');
    await click('New file');
    const dialog = await screen.findByRole('dialog');
    const path = within(dialog).getByRole('textbox', { name: /Path/ });
    expect(path).toHaveValue('billings/'); // where the open file is
    await userEvent.type(path, 'metrics.md');
    expect(await within(dialog).findByText('billings/metrics.md already exists.')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Create' })).toBeDisabled();
    await userEvent.clear(path);
    await userEvent.type(path, 'billings/new.md{Enter}');

    expect((await editor('billings/new.md')).value).toBe('');
    expect(window.location.hash).toBe('#/products/acme/files/billings/new.md');
    expect(await file('new\\.md')).toHaveTextContent('new');
    await click('Delete file');
    await waitFor(() => expect(screen.queryByText('1 unsaved')).not.toBeInTheDocument());
    expect(screen.queryByRole('link', { name: /^new\.md/ })).not.toBeInTheDocument();
  });

  test('deleting a file with unsaved text asks first', async () => {
    open('#/products/acme/files/brand.md');
    await userEvent.type(await editor('brand.md'), ' Mine.');
    await click('Delete file');
    const asked = await screen.findByRole('dialog', { name: 'Delete brand.md?' });
    expect(within(asked).getByText('What you typed in it isn’t saved and will be lost.')).toBeInTheDocument();
    await userEvent.click(within(asked).getByRole('button', { name: 'Cancel' }));
    expect((await editor('brand.md')).value).toBe('Amounts are USD. Mine.');

    await click('Delete file');
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText('Deleted when you save')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  test('deleting a file waits for the save, and can be undone', async () => {
    open('#/products/acme/files/brand.md');
    await click('Delete file');

    expect(await screen.findByText('Deleted when you save')).toBeInTheDocument();
    expect(screen.queryByText(/Still in GitLab/)).not.toBeInTheDocument();
    expect(await file('brand\\.md')).toHaveTextContent('deleted');
    await click('Undo changes');
    expect(await editor('brand.md')).toBeInTheDocument();
  });

  test('a file from GitLab can be deleted, and it may come back', async () => {
    open('#/products/acme/files/billings/metrics.md');
    await click('Delete file');

    expect(await screen.findByText('Deleted when you save')).toBeInTheDocument();
    expect(screen.getByText('Still in GitLab? The next push brings it back.')).toBeInTheDocument();
  });

  test('a pipeline that takes over a file being edited doesn’t take the text away', async () => {
    let files: object = { 'brand.md': page('Amounts are USD.') };
    const text = () => ({ body: { version: 'v', files } });
    open('#/products/acme/files/brand.md', { ...ACME, 'GET /products/acme/text': text });
    await userEvent.type(await editor('brand.md'), ' Mine.');
    files = { 'brand.md': git('Amounts are USD.') };
    await userEvent.click(await screen.findByRole('tab', { name: 'What Claude reads' }));
    await userEvent.click(await screen.findByRole('tab', { name: 'Team’s text' }));
    await userEvent.click(await file('brand\\.md'));

    expect(await screen.findByText('Uploaded via GitLab, can’t be edited here')).toBeInTheDocument();
    expect(screen.getByText('Your unsaved text')).toBeInTheDocument();
    expect(screen.getByText('Amounts are USD. Mine.')).toBeInTheDocument();
  });

  test('Markdown has a preview, JSON has none', async () => {
    open('#/products/acme/files/brand.md', withText({ 'brand.md': page('# Money\n\nIn **USD**.'), 'a.json': page('{}') }));
    await click('Preview');
    expect(await screen.findByRole('heading', { name: 'Money' })).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'brand.md' })).not.toBeInTheDocument();
    await click('Preview');
    expect(await editor('brand.md')).toBeInTheDocument();

    await userEvent.click(await file('a\\.json'));
    expect(await editor('a.json')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Preview' })).not.toBeInTheDocument();
  });

  test('an upload keeps the unsaved edits', async () => {
    open('#/products/acme/files/brand.md', { ...ACME, 'PUT /products/acme': { status: 202, body: { products: ['acme'], skipped: {} } } });
    await userEvent.type(await editor('brand.md'), ' Mine.');
    await click('Upload files');
    const dialog = await screen.findByRole('dialog');
    await userEvent.upload(within(dialog).getByLabelText('Files'), new File(['Hi.'], 'other.md'));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Upload' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect((await editor('brand.md')).value).toBe('Amounts are USD. Mine.');
  });
});

describe('deleting a domain', () => {
  const FILES = { 'brand.md': page('B'), 'billings/a.md': page('A'), 'billings/git.md': git('G'), 'notes/n.md': page('N'), 'tables/t.md': page('T') };

  test('it asks, then goes at once, with its unsaved edits only', async () => {
    let files: object = FILES;
    const calls = open('#/products/acme/files/billings/a.md', {
      ...ACME,
      'GET /products/acme/text': () => ({ body: { version: 'v', files } }),
      'DELETE /products/acme/domains/billings': { status: 204 },
    });
    await userEvent.type(await editor('billings/a.md'), '2');
    await userEvent.click(await file('brand\\.md'));
    await userEvent.type(await editor('brand.md'), '2');
    await userEvent.click(await file('a\\.md'));
    await click('Delete domain billings');

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Delete billings?')).toBeInTheDocument();
    expect(within(dialog).getByText('Its 2 files go at once, as a new version. 1 has unsaved edits.')).toBeInTheDocument();
    expect(within(dialog).getByText('Still in GitLab? The next push brings it back.')).toBeInTheDocument();
    expect(calls.some((call) => call.method === 'DELETE')).toBe(false);

    const asked = calls.filter((call) => call.path === '/products/acme/status').length;
    const { 'brand.md': brand } = FILES;
    files = { 'brand.md': brand };
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: /^billings/ })).not.toBeInTheDocument());
    expect(calls.filter((call) => call.method === 'DELETE').map((call) => call.path)).toEqual(['/products/acme/domains/billings']);
    expect(calls.filter((call) => call.path === '/products/acme/status').length).toBeGreaterThan(asked);
    expect(window.location.hash).toBe('#/products/acme/files');
    expect(screen.getByText('1 unsaved')).toBeInTheDocument();
  });

  test('a failure says why and changes nothing', async () => {
    const calls = open('#/products/acme/files/billings/a.md', {
      ...withText(FILES),
      'DELETE /products/acme/domains/billings': { status: 502, body: { detail: 'a hiccup' } },
    });
    await userEvent.type(await editor('billings/a.md'), '2');
    await click('Delete domain billings');
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));

    expect(await within(screen.getByRole('dialog')).findByText('a hiccup')).toBeInTheDocument();
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    expect((await editor('billings/a.md')).value).toBe('A2');
    expect(calls.filter((call) => call.method === 'DELETE')).toHaveLength(1);
  });

  test('only domains can go, and only from the team’s text', async () => {
    open('#/products/acme/files', withText(FILES));
    for (const name of ['billings', 'notes', 'tables']) await userEvent.click(await folder(name));
    expect(screen.getAllByRole('button', { name: /^Delete domain/ }).map((button) => button.getAttribute('aria-label'))).toEqual([
      'Delete domain billings',
    ]);
    await userEvent.click(await screen.findByRole('tab', { name: 'What Claude reads' }));
    await folder('acme');
    expect(screen.queryByRole('button', { name: /^Delete domain/ })).not.toBeInTheDocument();
  });

  test('with nothing left to build, the page says what Claude still reads', async () => {
    const says = 'Nothing left to build. Claude still reads the last build: delete the product to remove it.';
    open('#/products/acme/files', { ...withText({}), 'GET /products/acme/status': { body: { ...READY, state: 'waiting' } } });
    expect(await screen.findByText(says)).toBeInTheDocument();
  });

  test('a product that never built says nothing of the kind', async () => {
    open('#/products/acme/files', { ...withText({}), 'GET /products/acme/status': { body: { ...READY, state: 'waiting', built_at: null } } });
    expect(await screen.findByText('No text yet.')).toBeInTheDocument();
    expect(screen.queryByText(/Nothing left to build/)).not.toBeInTheDocument();
  });
});

describe('leaving with unsaved edits', () => {
  const leave = () => {
    const event = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };

  test('another product or the list asks first', async () => {
    open('#/products/acme/files/brand.md', { ...ACME, 'GET /products': { body: { products: ['acme'] } } });
    const box = await editor('brand.md');
    expect(leave()).toBe(false);
    await userEvent.type(box, ' Mine.');
    expect(leave()).toBe(true);

    await userEvent.click(screen.getByRole('link', { name: 'All products' }));
    const asked = await screen.findByRole('dialog', { name: 'Leave acme?' });
    expect(within(asked).getByText('Your unsaved edits will be lost.')).toBeInTheDocument();
    expect(window.location.hash).toBe('#/products/acme/files/brand.md');
    await userEvent.click(within(asked).getByRole('button', { name: 'Stay' }));
    expect((await editor('brand.md')).value).toBe('Amounts are USD. Mine.');

    await userEvent.click(screen.getByRole('link', { name: 'All products' }));
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Leave' }));
    expect(await screen.findByRole('link', { name: 'acme' })).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(leave()).toBe(false);
  });

  test('another product’s link opens that product, once they agree', async () => {
    const calls = open('#/products/acme/files/brand.md', { ...ACME, 'GET /products/beta/status': { body: READY } });
    await userEvent.type(await editor('brand.md'), ' Mine.');
    window.location.hash = '#/products/beta';
    const asked = await screen.findByRole('dialog', { name: 'Leave acme?' });
    expect(calls.some((call) => call.path.startsWith('/products/beta'))).toBe(false);
    await userEvent.click(within(asked).getByRole('button', { name: 'Leave' }));

    expect(await screen.findByRole('heading', { name: 'beta' })).toBeInTheDocument();
    expect(window.location.hash).toBe('#/products/beta');
  });

  test('deleting the product doesn’t ask twice', async () => {
    open('#/products/acme/files/brand.md', { ...ACME, 'GET /products': { body: { products: [] } }, 'DELETE /products/acme': { status: 204 } });
    await userEvent.type(await editor('brand.md'), ' Mine.');
    await click('Delete product');
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(window.location.hash).toBe('#/'));
    expect(await screen.findByRole('button', { name: 'New product' })).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  test('a session that ends keeps the edits, says so, and stops saying so once signed in again', async () => {
    let signedIn = true;
    const guarded = (body: object) => () => (signedIn ? { body } : { status: 401, body: { detail: 'Not signed in' } });
    open('#/products/acme/files/brand.md', {
      'GET /session': guarded(SESSION),
      'GET /products/acme/status': guarded(READY),
      'GET /products/acme/versions': guarded({ versions: VERSIONS }),
      'GET /products/acme/text': guarded(TEXT),
      'GET /products/acme': guarded(BUILT),
    });
    await userEvent.type(await editor('brand.md'), ' Mine.');
    signedIn = false;
    await userEvent.click(screen.getByRole('tab', { name: 'Versions' }));

    expect(await screen.findByText('You’re signed out')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('target', '_blank');
    expect(leaving.leaveFor).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('tab', { name: 'Files' })); // its text can't be loaded again now
    expect((await editor('brand.md')).value).toBe('Amounts are USD. Mine.');
    expect(screen.getByRole('button', { name: 'Review' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'What Claude reads' })); // never loaded yet

    signedIn = true;
    window.dispatchEvent(new Event('focus'));
    await waitFor(() => expect(screen.queryByText('You’re signed out')).not.toBeInTheDocument());
    expect(await folder('acme')).toBeInTheDocument(); // what couldn't load does now
  });

  test('signed out, a dialog says why nothing happens', async () => {
    open('#/products/acme/files/brand.md', {
      ...withText({ 'brand.md': page('B'), 'billings/a.md': page('A') }),
      'DELETE /products/acme/domains/billings': { status: 401, body: { detail: 'Not signed in' } },
    });
    await userEvent.type(await editor('brand.md'), '2');
    await click('Delete domain billings');
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));

    expect(await within(dialog).findByText('You’re signed out. Sign in in another tab, then try again.')).toBeInTheDocument();
  });
});
