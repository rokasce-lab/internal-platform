import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, test, vi } from 'vitest';
import { App } from './App';
import * as leaving from './leaveFor';

const leaveFor = vi.spyOn(leaving, 'leaveFor').mockImplementation(() => {});
beforeEach(() => leaveFor.mockClear());

type Answer = { status?: number; body: unknown; then?: 'cut' | 'open' };
type Call = { route: string; body: unknown };

/** An answer that isn't over: cut, as the proxy in front of the vibe environment does (the error is Chromium's), or open. */
function unfinished(body: string, then: 'cut' | 'open'): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(body));
      if (then === 'cut') setTimeout(() => controller.error(new TypeError('network error')), 50);
    },
  });
}

/** The server, by "METHOD /path"; a string body is sent as it is. */
function server(routes: Record<string, Answer>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const route = `${init.method ?? 'GET'} ${url}`;
    calls.push({ route, body: typeof init.body === 'string' ? JSON.parse(init.body) : undefined });
    const { status = 200, body, then } = routes[route] ?? { status: 404, body: { detail: `no ${route}` } };
    if (status === 204) return new Response(null, { status });
    if (then) return new Response(unfinished(body as string, then), { status });
    return new Response(typeof body === 'string' ? body : JSON.stringify(body), { status });
  });
  return calls;
}

function open(path: string) {
  window.history.replaceState(null, '', path);
  render(<App />);
}

const MINE = { email: 'ana@example.com', isAdmin: false, conversations: [{ id: 'c1', owner: 'ana@example.com', title: 'Revenue', updatedAt: 0, turns: 1 }] };

const run = (status: string, parts: unknown[]) => ({
  agent: 'finance', label: 'Finance agent', status, toolCalls: 1, durationMs: 1500, message: { id: 'x', role: 'assistant', parts },
});
const query = { type: 'dynamic-tool', toolName: 'bq-finance_run_query', toolCallId: 'q', state: 'output-available', input: { sql: 'SELECT 1' }, output: { content: [] } };
// As apps/agent-chat sends it (its tests check these chunks and their order).
const STREAM = [
  { type: 'start', messageId: 'a1', messageMetadata: { turnId: 't1' } },
  { type: 'start-step' },
  { type: 'tool-input-start', toolCallId: '1', toolName: 'finance', dynamic: false },
  { type: 'tool-input-available', toolCallId: '1', toolName: 'finance', input: { task: 'Revenue in 2026?' }, dynamic: false },
  { type: 'tool-output-available', toolCallId: '1', output: run('running', [query]), preliminary: true },
  { type: 'tool-output-available', toolCallId: '1', output: run('done', [query, { type: 'text', text: 'It was 42.' }]) },
  { type: 'finish-step' },
  { type: 'start-step' },
  { type: 'text-start', id: 't' },
  { type: 'text-delta', id: 't', delta: 'Revenue ' },
  { type: 'text-delta', id: 't', delta: 'was 42.' },
  { type: 'text-end', id: 't' },
  { type: 'finish-step' },
  { type: 'finish' },
];
const sse = (chunks: unknown[]) => [': keep-alive', ...chunks.map(c => `data: ${JSON.stringify(c)}`), 'data: [DONE]', ''].join('\n\n');

test('asking a question shows the agent at work, the answer and its trace', async () => {
  const calls = server({
    'GET /api/conversations': { body: MINE },
    'GET /api/conversations/c1': { body: { messages: [], running: false } },
    'POST /api/chat': { body: sse(STREAM) },
  });
  open('/c/c1');
  await userEvent.type(await screen.findByPlaceholderText('Ask a question…'), 'Revenue?{Enter}');

  await screen.findByText('Revenue was 42.');
  expect(screen.getByText('→ Finance agent · done · 1 tool call · 1.5 s')).toBeInTheDocument();
  expect(screen.getByText('It was 42.')).toBeInTheDocument();
  expect(screen.getByText('bq-finance_run_query · output-available')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'View trace' })).toHaveAttribute('href', '/debug/c1#turn-t1');

  const sent = calls.find(c => c.route === 'POST /api/chat')!.body as { id: string; message: { role: string; parts: unknown[] } };
  expect(sent).toMatchObject({ id: 'c1', message: { role: 'user', parts: [{ type: 'text', text: 'Revenue?' }] } });
  await waitFor(() => expect(calls.filter(c => c.route === 'GET /api/conversations')).toHaveLength(2)); // the sidebar
});

test('a cut connection is picked up again', async () => {
  const calls = server({
    'GET /api/conversations': { body: MINE },
    'GET /api/conversations/c1': { body: { messages: [], running: false } },
    'POST /api/chat': { body: sse(STREAM.slice(0, 10)).replace('data: [DONE]', ''), then: 'cut' },
    'GET /api/chat/c1/stream': { body: sse(STREAM) },
  });
  open('/c/c1');
  await userEvent.type(await screen.findByPlaceholderText('Ask a question…'), 'Revenue?{Enter}');
  await screen.findByText('Revenue was 42.');
  expect(screen.getAllByText('→ Finance agent · done · 1 tool call · 1.5 s')).toHaveLength(1);
  expect(screen.queryByText(/^Error/)).toBeNull();
  expect(calls.filter(c => c.route === 'POST /api/chat')).toHaveLength(1);
});

test('a refused question says why in words', async () => {
  server({
    'GET /api/conversations': { body: MINE },
    'GET /api/conversations/c1': { body: { messages: [], running: false } },
    'POST /api/chat': { status: 409, body: { detail: 'A turn is already running in this conversation.' } },
  });
  open('/c/c1');
  await userEvent.type(await screen.findByPlaceholderText('Ask a question…'), 'Revenue?{Enter}');
  expect(await screen.findByText('Error: A turn is already running in this conversation.')).toBeInTheDocument();
});

test('after a server restart the page tries again, then reads what was stored', async () => {
  const routes: Record<string, Answer> = {
    'GET /api/conversations': { body: MINE },
    'GET /api/conversations/c1': { body: { messages: [], running: false } },
    'POST /api/chat': { body: sse(STREAM.slice(0, 10)).replace('data: [DONE]', ''), then: 'cut' },
    'GET /api/chat/c1/stream': { status: 502, body: 'Bad gateway' },
  };
  const calls = server(routes);
  const tries = () => calls.filter(c => c.route === 'GET /api/chat/c1/stream').length;
  open('/c/c1');
  await userEvent.type(await screen.findByPlaceholderText('Ask a question…'), 'Revenue?{Enter}');
  await waitFor(() => expect(tries()).toBe(1));
  routes['GET /api/chat/c1/stream'] = { status: 204, body: null };
  await waitFor(() => expect(leaveFor).toHaveBeenCalledWith('/c/c1'), { timeout: 2500 });
  expect(tries()).toBe(2);
});

test('a page opened mid-turn shows the turn, and Stop stops it on the server', async () => {
  const asked = { id: 'q1', role: 'user', parts: [{ type: 'text', text: 'Revenue?' }] };
  const calls = server({
    'GET /api/conversations': { body: MINE },
    'GET /api/conversations/c1': { body: { messages: [asked], running: true } },
    'GET /api/chat/c1/stream': { body: sse(STREAM.slice(0, 10)).replace('data: [DONE]', ''), then: 'open' },
    'POST /api/chat/c1/stop': { status: 204, body: null },
  });
  open('/c/c1');
  await screen.findByText('→ Finance agent · done · 1 tool call · 1.5 s');
  await userEvent.click(await screen.findByRole('button', { name: 'Stop' }));
  expect(calls.map(c => c.route)).toContain('POST /api/chat/c1/stop');
  expect(await screen.findByRole('button', { name: 'Send' })).toBeInTheDocument();
});

test('answers are Markdown, with charts; questions stay as typed', async () => {
  const spec = { type: 'bar', title: 'Billings', x: 'week', y: ['new'], data: [{ week: 'W49', new: 1200 }] };
  const block = (json: string) => '```chart\n' + json + '\n```';
  const text = ['**Up** <b>raw</b>', '| a |\n|---|\n| cell |', block(JSON.stringify(spec)), block('{"type": "bar"')].join('\n\n');
  server({
    'GET /api/conversations': { body: MINE },
    'GET /api/conversations/c1': {
      body: {
        running: false,
        messages: [
          { id: 'q', role: 'user', parts: [{ type: 'text', text: '**as typed**' }] },
          { id: 'a', role: 'assistant', parts: [{ type: 'text', text }] },
        ],
      },
    },
  });
  open('/c/c1');
  expect(await screen.findByText('**as typed**')).toBeInTheDocument();
  expect(screen.getByText('Up').tagName).toBe('STRONG');
  expect(screen.getByText(/<b>raw<\/b>/)).toBeInTheDocument(); // HTML is shown, not rendered
  expect(screen.getByRole('cell', { name: 'cell' })).toBeInTheDocument();
  expect(screen.getByText('Billings').tagName).toBe('FIGCAPTION');
  expect(screen.getByRole('cell', { name: '1,200', hidden: true })).toBeInTheDocument();
  expect(screen.getByText(/^Chart \(not drawn yet/)).toBeInTheDocument();
});

test('an admin edits a prompt and restores an old version', async () => {
  const version = (id: number, text: string) => ({ id, text, note: '', createdBy: 'root@example.com', createdAt: 0 });
  const prompt = {
    key: 'finance.instructions', agent: 'finance', agentLabel: 'Finance agent', field: 'instructions', title: 'System prompt',
    help: 'Help', defaultText: 'Default', text: 'Two', version: 2, versions: [version(2, 'Two'), version(1, 'One')],
  };
  const answers: Record<string, Answer> = {
    'GET /api/prompts': { body: [prompt] },
    'POST /api/prompts/finance.instructions': { status: 400, body: { detail: 'Not saved: too long.' } },
  };
  const calls = server(answers);
  open('/admin/prompts');
  const field = await screen.findByRole('textbox', { name: 'System prompt' });
  await userEvent.type(field, ' and a half');
  await userEvent.type(screen.getByRole('textbox', { name: 'Change note' }), 'why');
  await userEvent.click(screen.getByRole('button', { name: 'Save new version' }));
  await screen.findByText('Not saved: too long.');
  expect(field).toHaveValue('Two and a half'); // what was typed is not lost

  answers['POST /api/prompts/finance.instructions'] = { body: { message: 'Restored version 1, saved as version 3.' } };
  answers['GET /api/prompts'] = { body: [{ ...prompt, text: 'One', version: 3 }] };
  await userEvent.click(screen.getByRole('button', { name: 'Restore this version', hidden: true }));
  await screen.findByText('Restored version 1, saved as version 3.');
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'System prompt' })).toHaveValue('One'));

  answers['GET /api/prompts'] = { status: 502, body: 'Bad gateway' };
  await userEvent.click(screen.getByRole('button', { name: 'Restore this version', hidden: true }));
  await screen.findByText('The server answered 502.');
  expect(screen.getByRole('textbox', { name: 'System prompt' })).toBeInTheDocument(); // nor when the list can't be read
  expect(calls.filter(c => c.route.startsWith('POST')).map(c => c.body)).toEqual([
    { text: 'Two and a half', note: 'why' },
    { restore: 1 },
    { restore: 1 },
  ]);
});

test('a failed answer says why', async () => {
  server({
    'GET /api/conversations': { body: MINE },
    'GET /api/conversations/c1': { body: { messages: [], running: false } },
    'POST /api/chat': { body: sse([...STREAM.slice(0, 2), { type: 'error', errorText: 'nexos is down' }]) },
  });
  open('/c/c1');
  await userEvent.type(await screen.findByPlaceholderText('Ask a question…'), 'Revenue?{Enter}');
  expect(await screen.findByText('Error: nexos is down')).toBeInTheDocument();
});

test('the first page is a new chat', async () => {
  server({ 'GET /api/conversations': { body: MINE } });
  open('/');
  await waitFor(() => expect(window.location.pathname).toMatch(/^\/c\/[0-9a-f-]{36}$/));
});

test('one menu leads to every page, business context included', async () => {
  server({
    'GET /api/conversations': { body: { ...MINE, isAdmin: true } },
    'GET /business-context/api/v1/session': { body: { name: 'ana@example.com' } },
    'GET /business-context/api/v1/products': { body: { products: ['acme'] } },
    'GET /business-context/api/v1/products/acme/status': { body: { state: 'ready', reason: '', built_at: null } },
  });
  open('/business-context/');
  expect(await screen.findByRole('link', { name: 'acme' })).toBeInTheDocument();
  await screen.findByRole('link', { name: 'Agent prompts' });
  const menu = within(screen.getByRole('navigation', { name: 'Pages' })).getAllByRole('link');
  expect(menu.map(link => link.getAttribute('href'))).toEqual(['/', '/business-context/', '/debug', '/admin/prompts']);
  expect(screen.getByRole('link', { current: 'page' })).toHaveTextContent('Business context');
});

test('signed out, every page goes to sign in', async () => {
  const signedOut = { status: 401, body: { detail: 'Not signed in.' } };
  server({ 'GET /api/conversations?everyone=true': signedOut });
  open('/debug');
  await waitFor(() => expect(leaveFor).toHaveBeenCalledWith('/login?next=%2Fdebug'));
});

test('signing in passes the return address and goes where the server says', async () => {
  const calls = server({ 'POST /api/login': { body: { next: '/business-context/' } } });
  open('/login?next=/business-context/');
  await userEvent.type(screen.getByLabelText('Email'), 'ana@example.com');
  await userEvent.type(screen.getByLabelText('Password'), 'pw{Enter}');
  await waitFor(() => expect(leaveFor).toHaveBeenCalledWith('/business-context/'));
  expect(calls[0].body).toEqual({ email: 'ana@example.com', password: 'pw', next: '/business-context/' });
});

test('a wrong password says so and stays', async () => {
  server({ 'POST /api/login': { status: 401, body: { detail: 'Wrong email or password.' } } });
  open('/login');
  await userEvent.type(screen.getByLabelText('Email'), 'ana@example.com');
  await userEvent.type(screen.getByLabelText('Password'), 'no{Enter}');
  expect(await screen.findByRole('alert')).toHaveTextContent('Wrong email or password.');
  expect(leaveFor).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Sign in' })).toBeEnabled();
});

test('a trace shows its spans, and the conversation can be deleted', async () => {
  const span = { parentId: null, status: 'ok', input: null, output: null, attrs: {}, error: null, startedAt: 0, endedAt: 2000 };
  const spans = [
    { ...span, id: '1', kind: 'agent', name: 'orchestrator' },
    { ...span, id: '2', kind: 'model', name: 'a-model', parentId: '1', attrs: { inputTokens: 10, outputTokens: 2, finishReason: 'stop' } },
  ];
  const turn = { id: 't1', source: 'ui', question: 'Revenue?', answer: '42', status: 'ok', error: null, startedAt: 0, endedAt: 2000, spans };
  const calls = server({
    'GET /api/conversations/c1/trace': { body: { owner: 'ana@example.com', title: 'Revenue', turns: [turn] } },
    'DELETE /api/conversations/c1': { body: {} },
  });
  open('/debug/c1#turn-t1');
  expect(await screen.findByText(/1 model calls · 10 in \/ 2 out tokens/)).toBeInTheDocument();
  expect(within(screen.getByText('a-model').closest('summary')!).getByText('2.00 s · 10 in / 2 out · stop')).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: 'Delete conversation and traces' }));
  await waitFor(() => expect(leaveFor).toHaveBeenCalledWith('/debug'));
  expect(calls.map(c => c.route)).toContain('DELETE /api/conversations/c1');
});
