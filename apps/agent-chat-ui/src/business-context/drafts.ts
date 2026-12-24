// The edits nobody has saved yet, by path. Pure: Product holds them.
import type { TextFile } from './api';

/** `was`: the saved text it started from, null for a new file; `now`: the text to save, null to delete the file. */
export type Edit = { was: string | null; now: string | null };
export type Edits = Record<string, Edit>;

type Files = Record<string, { text: string }>;

const textIn = (files: Files, path: string) => files[path]?.text ?? null;
const keep = (edits: Edits, wanted: (path: string) => boolean): Edits =>
  Object.fromEntries(Object.entries(edits).filter(([path]) => wanted(path)));

/** `path` now reads `now`. Back at the text it started from, there is nothing to save. */
export function edited(edits: Edits, path: string, stored: string | null, now: string | null): Edits {
  const was = path in edits ? edits[path].was : stored;
  return now === was ? without(edits, path) : { ...edits, [path]: { was, now } };
}

export const without = (edits: Edits, path: string): Edits => keep(edits, (other) => other !== path);
export const withoutDomain = (edits: Edits, domain: string): Edits => keep(edits, (path) => domainOf(path) !== domain);

/** The edits someone else's change got in the way of: the saved text is neither `was` nor `now`. */
export const conflicts = (edits: Edits, files: Files): string[] =>
  Object.keys(edits).filter((path) => ![edits[path].was, edits[path].now].includes(textIn(files, path)));

/** Without those that are saved already, such as by a save whose answer got lost; the same object when there are none. */
export function settled(edits: Edits, files: Files): Edits {
  const left = keep(edits, (path) => edits[path].now !== textIn(files, path));
  return Object.keys(left).length === Object.keys(edits).length ? edits : left;
}

/** What is left to save once `sent` is saved: what was typed since it was sent starts from the text it saved. */
export const afterSave = (edits: Edits, sent: Edits): Edits =>
  Object.fromEntries(
    Object.entries(edits)
      .filter(([path, { now }]) => !(path in sent) || now !== sent[path].now)
      .map(([path, { was, now }]) => [path, { was: path in sent ? sent[path].now : was, now }]),
  );

/** The files as they are once the edits are saved. */
export function saved(files: Record<string, TextFile>, edits: Edits): Record<string, TextFile> {
  const after = { ...files };
  for (const [path, { now }] of Object.entries(edits)) {
    if (now === null) delete after[path];
    else after[path] = { text: now, kind: 'page', by: '' };
  }
  return after;
}

/** Why a new file can't have this path; the service has the last word when it is saved. */
export function nameProblem(path: string, taken: string[]): string | undefined {
  const steps = path.split('/');
  if (path.includes('\\') || steps.some((step) => ['', '.', '..'].includes(step))) return 'Not a file path.';
  if (!/[^/]\.(md|txt|json)$/.test(path)) return 'End it in .md, .txt or .json.';
  if (steps.length > 1 && !/^[a-z0-9_-]{1,80}$/.test(steps[0])) return 'The first folder takes lowercase letters, digits, - and _.';
  if (taken.includes(path)) return `${path} already exists.`;
}

const RESERVED = ['dbt', 'tables', 'notes']; // folders the service never takes for domains (parts.py)

export function domainOf(path: string): string | undefined {
  const [first, ...rest] = path.split('/');
  return rest.length && !RESERVED.includes(first) ? first : undefined;
}
