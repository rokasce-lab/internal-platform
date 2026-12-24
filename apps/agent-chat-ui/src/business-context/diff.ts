// The lines that differ between two texts.

/** `gap`: unchanged lines left out, its text says how many. */
export type Line = { kind: 'same' | 'added' | 'removed' | 'gap'; text: string };

const MOST_CELLS = 4_000_000; // of the comparison's table: about 2,000 changed lines on each side

const linesOf = (text: string) => (text === '' ? [] : text.split('\n'));
const all = (kind: Line['kind'], lines: string[]): Line[] => lines.map((text) => ({ kind, text }));

/** Unchanged lines show only within `context` lines of a change. */
export function lineDiff(was: string, now: string, context = 3): Line[] {
  const [a, b] = [linesOf(was), linesOf(now)];
  const most = Math.min(a.length, b.length);
  let start = 0;
  while (start < most && a[start] === b[start]) start++;
  let end = 0;
  while (end < most - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;
  const changed = between(a.slice(start, a.length - end), b.slice(start, b.length - end));
  return withGaps([...all('same', a.slice(0, start)), ...changed, ...all('same', a.slice(a.length - end))], context);
}

/** By the longest common subsequence; texts too long for that count as wholly different. */
function between(a: string[], b: string[]): Line[] {
  const width = b.length + 1;
  if ((a.length + 1) * width > MOST_CELLS) return [...all('removed', a), ...all('added', b)];
  const common = new Uint32Array((a.length + 1) * width); // [i, j]: how many lines a from i and b from j have in common
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      common[i * width + j] =
        a[i] === b[j] ? common[(i + 1) * width + j + 1] + 1 : Math.max(common[(i + 1) * width + j], common[i * width + j + 1]);
  const lines: Line[] = [];
  let [i, j] = [0, 0];
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) {
      lines.push({ kind: 'same', text: a[i] });
      i++;
      j++;
    } else if (j === b.length || (i < a.length && common[(i + 1) * width + j] >= common[i * width + j + 1])) lines.push({ kind: 'removed', text: a[i++] });
    else lines.push({ kind: 'added', text: b[j++] });
  }
  return lines;
}

function withGaps(lines: Line[], context: number): Line[] {
  const shown = new Set<number>();
  lines.forEach((line, at) => {
    if (line.kind !== 'same') for (let near = at - context; near <= at + context; near++) shown.add(near);
  });
  const found: Line[] = [];
  let hidden = 0;
  const gap = () => {
    if (hidden) found.push({ kind: 'gap', text: hidden === 1 ? '1 unchanged line' : `${hidden} unchanged lines` });
    hidden = 0;
  };
  lines.forEach((line, at) => {
    if (!shown.has(at)) return hidden++;
    gap();
    found.push(line);
  });
  gap();
  return found;
}
