import { expect, test } from 'vitest';
import { afterSave, conflicts, domainOf, edited, nameProblem, saved, settled } from './drafts';

test('an edit remembers the text it started from', () => {
  const once = edited({}, 'a.md', 'A', 'A2');
  expect(edited(once, 'a.md', 'A saved meanwhile', 'A3')).toEqual({ 'a.md': { was: 'A', now: 'A3' } });
  expect(edited({}, 'a.md', null, '')).toEqual({ 'a.md': { was: null, now: '' } });
});

test('typing it back, or deleting a new file, leaves nothing to save', () => {
  expect(edited(edited({}, 'a.md', 'A', 'A2'), 'a.md', 'A', 'A')).toEqual({});
  expect(edited(edited({}, 'new.md', null, 'N'), 'new.md', null, null)).toEqual({});
});

test('an edit clashes when the saved text is neither where it started nor where it goes', () => {
  const edits = {
    'changed.md': { was: 'A', now: 'A2' },
    'gone.md': { was: 'B', now: 'B2' },
    'made-first.md': { was: null, now: 'mine' },
    'same-edit.md': { was: 'C', now: 'C2' },
    'untouched.md': { was: 'D', now: 'D2' },
    'both-deleted.md': { was: 'E', now: null },
  };
  const files = {
    'changed.md': { text: 'A3' },
    'made-first.md': { text: 'theirs' },
    'same-edit.md': { text: 'C2' },
    'untouched.md': { text: 'D' },
  };

  expect(conflicts(edits, files)).toEqual(['changed.md', 'gone.md', 'made-first.md']);
  expect(Object.keys(settled(edits, files))).toEqual(['changed.md', 'gone.md', 'made-first.md', 'untouched.md']);
  const pending = { 'untouched.md': edits['untouched.md'] };
  expect(settled(pending, files)).toBe(pending); // nothing to drop: the same object, so nothing renders again
});

test('saving puts the edits in the files, as a person’s', () => {
  const files = { 'a.md': { text: 'A', kind: 'page' as const, by: 'ana' }, 'git.md': { text: 'G', kind: 'pipeline' as const, by: 'g' } };
  const edits = { 'a.md': { was: 'A', now: 'A2' }, 'git.md': { was: 'G', now: null }, 'new.md': { was: null, now: '' } };

  expect(saved(files, edits)).toEqual({ 'a.md': { text: 'A2', kind: 'page', by: '' }, 'new.md': { text: '', kind: 'page', by: '' } });
});

test.each([
  ['', 'Not a file path.'],
  ['/a.md', 'Not a file path.'],
  ['a//b.md', 'Not a file path.'],
  ['../a.md', 'Not a file path.'],
  ['a\\b.md', 'Not a file path.'],
  ['a/', 'Not a file path.'],
  ['a', 'End it in .md, .txt or .json.'],
  ['a.png', 'End it in .md, .txt or .json.'],
  ['.md', 'End it in .md, .txt or .json.'],
  ['My Folder/a.md', 'The first folder takes lowercase letters, digits, - and _.'],
  ['brand.md', 'brand.md already exists.'],
  ['Notes on costs.md', undefined],
  ['billings/Deep Folder/a.json', undefined],
])('a new file called %s: %s', (path, problem) => {
  expect(nameProblem(path, ['brand.md'])).toBe(problem);
});

test('a domain is a first folder, but not one kept for other things', () => {
  expect(['billings/a.md', 'billings/deep/a.md', 'brand.md', 'dbt/a.md', 'tables/a.md', 'notes/a.md'].map(domainOf)).toEqual(
    ['billings', 'billings', undefined, undefined, undefined, undefined],
  );
});

test('after a save, what changed since it was sent is an edit of the saved text', () => {
  const sent = { 'a.md': { was: 'A', now: 'A2' }, 'b.md': { was: 'B', now: 'B2' }, 'gone.md': { was: 'G', now: null } };
  const now = { ...sent, 'b.md': { was: 'B', now: 'B3' }, 'c.md': { was: null, now: 'C' } };

  expect(afterSave(now, sent)).toEqual({ 'b.md': { was: 'B2', now: 'B3' }, 'c.md': { was: null, now: 'C' } });
});
