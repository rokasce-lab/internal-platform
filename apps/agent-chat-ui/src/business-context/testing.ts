// The service, stubbed at fetch, for the tests.
import { vi } from 'vitest';

export type Answer = { status?: number; body?: unknown };
export type Call = { method: string; path: string; headers: Record<string, string>; body?: unknown; raw?: unknown };

/** Answers `fetch('/api/v1<path>')` from `routes` ("GET /products" → an answer, or a function giving the next one); the
 * calls made, in order. */
export function fakeApi(routes: Record<string, Answer | (() => Answer)>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const method = init.method ?? 'GET';
      const path = url.replace(/^.*?\/api\/v1/, '');
      const headers = Object.fromEntries(new Headers(init.headers).entries());
      const body = typeof init.body === 'string' ? JSON.parse(init.body) : undefined;
      calls.push({ method, path, headers, body, raw: init.body });
      const route = routes[`${method} ${path}`] ?? { status: 404, body: { detail: `no ${method} ${path}` } };
      const answer = typeof route === 'function' ? route() : route;
      const status = answer.status ?? 200;
      return new Response(status === 204 ? null : JSON.stringify(answer.body ?? {}), { status });
    }),
  );
  return calls;
}

export { BUILT, FAILED, READY, SESSION, TEXT, VERSIONS } from './fixtures';

/** A gzipped tar, unzipped. */
export async function gunzip(bytes: Uint8Array<ArrayBuffer>): Promise<Uint8Array> {
  const stream = new Response(bytes).body!.pipeThrough(new DecompressionStream('gzip'));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

const field = (bytes: Uint8Array) => new TextDecoder().decode(bytes).replace(/\0.*$/s, '');

/** A tar's files, read the way tar reads them, with whether each header's checksum is right. */
export function tarEntries(tar: Uint8Array): { path: string; text: string; checksumOk: boolean }[] {
  const found = [];
  for (let at = 0; at + 512 <= tar.length; ) {
    const header = tar.subarray(at, at + 512);
    if (header.every((byte) => byte === 0)) break;
    const size = parseInt(field(header.subarray(124, 136)), 8);
    const prefix = field(header.subarray(345, 500));
    const name = field(header.subarray(0, 100));
    const sum = header.reduce((total, byte, i) => total + (i >= 148 && i < 156 ? 32 : byte), 0);
    found.push({
      path: prefix ? `${prefix}/${name}` : name,
      text: new TextDecoder().decode(tar.subarray(at + 512, at + 512 + size)),
      checksumOk: sum === parseInt(field(header.subarray(148, 156)), 8),
    });
    at += 512 + Math.ceil(size / 512) * 512;
  }
  return found;
}
