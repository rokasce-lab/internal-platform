import { expect, test } from 'vitest';
import { lineDiff } from './diff';

const read = (was: string, now: string, context?: number) =>
  lineDiff(was, now, context).map(({ kind, text }) => `${{ same: ' ', added: '+', removed: '-', gap: '…' }[kind]}${text}`);
const lines = (count: number, name = 'line') => Array.from({ length: count }, (_, n) => `${name} ${n + 1}`);

test('one changed line among many shows with the lines around it', () => {
  const now = lines(20);
  now[9] = 'new';
  expect(read(lines(20).join('\n'), now.join('\n'))).toEqual([
    '…6 unchanged lines', ' line 7', ' line 8', ' line 9', '-line 10', '+new', ' line 11', ' line 12', ' line 13', '…7 unchanged lines',
  ]);
});

test('changes apart each show, and what stays between them isn’t a change', () => {
  expect(read('a\nb\nc\nd\ne', 'a\nB\nc\nd\nE\nf', 0)).toEqual(['…1 unchanged line', '-b', '+B', '…2 unchanged lines', '-e', '+E', '+f']);
  expect(read('a\nb\nc', 'b\nc\nd')).toEqual(['-a', ' b', ' c', '+d']);
});

test('a new file is all added, an emptied one all removed', () => {
  expect(read('', 'a\nb')).toEqual(['+a', '+b']);
  expect(read('a\nb', '')).toEqual(['-a', '-b']);
});

test('texts with little in common don’t take long', () => {
  const start = performance.now();
  const found = lineDiff(lines(5000).join('\n'), lines(5000, 'other').join('\n'));
  expect(performance.now() - start).toBeLessThan(1000);
  expect(found.filter((line) => line.kind === 'removed')).toHaveLength(5000);
  expect(found.filter((line) => line.kind === 'added')).toHaveLength(5000);
});
