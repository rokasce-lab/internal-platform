import { expect, test } from 'vitest';
import { folderTree, matching } from './tree';

const page = { git: false };
const pushed = { git: true };

test('files come before folders, a README first, then by name', () => {
  const tree = folderTree({ 'b/x.md': page, 'zeta.md': page, 'a/z.md': page, 'a/README.md': page, 'a/deep/y.md': page, 'alpha.md': page });

  expect(tree.files).toEqual(['alpha.md', 'zeta.md']);
  expect(tree.folders.map((folder) => folder.path)).toEqual(['a', 'b']);
  expect(tree.folders[0].files).toEqual(['a/README.md', 'a/z.md']);
  expect(tree.folders[0].folders).toMatchObject([{ name: 'deep', path: 'a/deep', files: ['a/deep/y.md'] }]);
});

test('a folder is GitLab’s only when every file under it is', () => {
  const tree = folderTree({ 'git/a.md': pushed, 'git/deep/b.md': pushed, 'mixed/a.md': pushed, 'mixed/deep/b.md': page });

  expect(tree.folders.map((folder) => [folder.path, folder.git])).toEqual([['git', true], ['mixed', false]]);
  expect(tree.git).toBe(false);
});

test('a search looks in paths and texts, whatever the case', () => {
  const files = { 'billings/metrics.md': { text: 'Net Revenue' }, 'costs/a.md': { text: 'Spend' }, 'revenue.md': { text: '' } };

  expect(matching(files, ' revenue ')).toEqual(['billings/metrics.md', 'revenue.md']);
  expect(matching(files, 'nothing like it')).toEqual([]);
  expect(matching(files, '')).toEqual(Object.keys(files));
});
