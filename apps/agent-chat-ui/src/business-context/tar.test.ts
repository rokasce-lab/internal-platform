import { expect, test } from 'vitest';
import { tarGz, uploadPath } from './tar';
import { gunzip, tarEntries } from './testing';

const bytes = (text: string) => new TextEncoder().encode(text);

test('files go into a gzipped tar at their paths, long paths too', async () => {
  const long = `${'folder/'.repeat(20)}metrics.md`; // 150 characters: past a tar name's 100
  const tar = await gunzip(await tarGz([
    { path: 'brand.md', data: bytes('Amounts are USD.') },
    { path: long, data: bytes('x'.repeat(600)) },
  ]));

  expect(tarEntries(tar)).toEqual([
    { path: 'brand.md', text: 'Amounts are USD.', checksumOk: true },
    { path: long, text: 'x'.repeat(600), checksumOk: true },
  ]);
  expect(tar.length % 512).toBe(0);
});

test('a path too long for a tar is refused, not cut', async () => {
  await expect(tarGz([{ path: 'x'.repeat(101), data: bytes('') }])).rejects.toThrow(/too long/);
});

test('a picked folder’s own name is left out of the paths', () => {
  const inFolder = new File(['x'], 'metrics.md');
  Object.defineProperty(inFolder, 'webkitRelativePath', { value: 'acme-docs/billings/metrics.md' });

  expect(uploadPath(inFolder)).toBe('billings/metrics.md');
  expect(uploadPath(new File(['x'], 'brand.md'))).toBe('brand.md');
});
