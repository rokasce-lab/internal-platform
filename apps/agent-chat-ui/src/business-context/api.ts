// business-context-service's API, through agent-chat's /business-context/api/. agent-chat signs
// people in: the browser sends its cookie by itself, and a 401 means there is none.
import type { Edits } from './drafts';

export class SignedOut extends Error {}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export type Session = { name: string };
export type Status = { state: 'waiting' | 'building' | 'ready' | 'failed'; reason: string; built_at: string | null };
export type Version = {
  id: string;
  at: string;
  by: string;
  change: string;
  rollback_of: string | null;
  current: boolean;
  restorable: boolean;
};
export type Built = { product: string; version: string; files: Record<string, string>; tables: { fqn: string }[] };

/** A stored text file, and who sent it last: a person on this page, or a pipeline (its files can't be edited here). */
export type TextFile = { text: string; kind: 'page' | 'pipeline'; by: string };
export type ProductText = { version: string; files: Record<string, TextFile> };

export type Pushed = { products: string[]; skipped: Record<string, string> };

const API = '/business-context/api/v1';

/** Sends bytes as a tar.gz, anything else as JSON. */
async function call<T>(method: string, path: string, body?: Uint8Array<ArrayBuffer> | object): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  const archive = body instanceof Uint8Array;
  if (body) headers['Content-Type'] = archive ? 'application/gzip' : 'application/json';
  const response = await fetch(`${API}${path}`, {
    method,
    headers,
    credentials: 'same-origin',
    body: archive || !body ? body : JSON.stringify(body),
  });
  if (response.status === 401) throw new SignedOut();
  if (!response.ok) throw new ApiError(response.status, await detail(response));
  return (response.status === 204 ? undefined : await response.json()) as T;
}

async function detail(response: Response): Promise<string> {
  try {
    const { detail, skipped } = await response.json();
    const why = typeof detail === 'string' ? detail : JSON.stringify(detail);
    const left = Object.entries((skipped ?? {}) as Record<string, string>).map(([path, reason]) => `${path}: ${reason}`);
    return left.length ? `${why} (${left.join('; ')})` : why;
  } catch {
    return `${response.status} ${response.statusText}`;
  }
}

const product = (name: string) => `/products/${encodeURIComponent(name)}`;

/** Who is signed in; an ApiError with status 403 for someone who isn't an admin. */
export const session = () => call<Session>('GET', '/session');
export const products = async () => (await call<{ products: string[] }>('GET', '/products')).products;
export const status = (name: string) => call<Status>('GET', `${product(name)}/status`);
export const versions = async (name: string) =>
  (await call<{ versions: Version[] }>('GET', `${product(name)}/versions`)).versions;
/** The last passing build; an ApiError with status 503 when none has passed. */
export const built = (name: string) => call<Built>('GET', product(name));
/** The team's text as it was sent, not as the build lays it out. */
export const productText = (name: string) => call<ProductText>('GET', `${product(name)}/text`);
/** Saves the edits as one version, all or none. An ApiError with status 409: files changed since `was`; 422: a path or
 * text the service doesn't take, or a pipeline's file. */
export const saveText = (name: string, edits: Edits) => call<{ version: string }>('POST', `${product(name)}/text`, { edits });
export const rollback = (name: string, version: string) =>
  call<Version>('POST', `${product(name)}/versions/${encodeURIComponent(version)}/rollback`);
/** Its text files and description; what the dbt manifest says about it stays. */
export const deleteDomain = (name: string, domain: string) =>
  call<void>('DELETE', `${product(name)}/domains/${encodeURIComponent(domain)}`);
export const deleteProduct = (name: string) => call<void>('DELETE', product(name));
/** Adds the archive's files to the product's text (a new name makes a new product); a build follows. */
export const upload = (name: string, archive: Uint8Array<ArrayBuffer>) => call<Pushed>('PUT', product(name), archive);
