// An upload's tar.gz, built in the browser: ustar headers, gzipped with the browser's own CompressionStream.

export type TarFile = { path: string; data: Uint8Array<ArrayBuffer> };

const encoder = new TextEncoder();

/** Where a picked file goes in the product's text: its path in a picked folder (without the folder's own name), else
 * its name. */
export function uploadPath(file: File): string {
  return file.webkitRelativePath ? file.webkitRelativePath.split('/').slice(1).join('/') : file.name;
}

/** The files as a gzipped ustar archive. A path tar can't hold is an error, never cut. */
export async function tarGz(files: TarFile[]): Promise<Uint8Array<ArrayBuffer>> {
  const mtime = Math.floor(Date.now() / 1000);
  const parts: Uint8Array<ArrayBuffer>[] = [];
  for (const { path, data } of files)
    parts.push(header(path, data.length, mtime), data, new Uint8Array((512 - (data.length % 512)) % 512));
  parts.push(new Uint8Array(1024)); // the end: two empty blocks
  const tar = new ReadableStream<Uint8Array<ArrayBuffer>>({
    start(controller) {
      for (const part of parts) controller.enqueue(part);
      controller.close();
    },
  });
  return new Uint8Array(await new Response(tar.pipeThrough(new CompressionStream('gzip'))).arrayBuffer());
}

function header(path: string, size: number, mtime: number): Uint8Array<ArrayBuffer> {
  const [prefix, name] = split(path);
  const block = new Uint8Array(512);
  const put = (at: number, value: string | Uint8Array) =>
    block.set(typeof value === 'string' ? encoder.encode(value) : value, at);
  const octal = (value: number, width: number) => `${value.toString(8).padStart(width - 1, '0')}\0`;
  put(0, name);
  put(100, '0000644\0'); // mode
  put(108, '0000000\0'); // uid
  put(116, '0000000\0'); // gid
  put(124, octal(size, 12));
  put(136, octal(mtime, 12));
  put(148, '        '); // the checksum counts its own field as spaces
  put(156, '0'); // a regular file
  put(257, 'ustar\0');
  put(263, '00');
  put(345, prefix);
  put(148, `${octal(block.reduce((sum, byte) => sum + byte, 0), 7)} `);
  return block;
}

/** ustar's prefix (up to 155 bytes) and name (up to 100), split at a '/'. */
function split(path: string): [Uint8Array<ArrayBuffer>, Uint8Array<ArrayBuffer>] {
  const bytes = encoder.encode(path);
  if (bytes.length <= 100) return [new Uint8Array(), bytes];
  for (let at = bytes.lastIndexOf(0x2f); at > 0; at = bytes.lastIndexOf(0x2f, at - 1))
    if (at <= 155 && bytes.length - at - 1 <= 100) return [bytes.subarray(0, at), bytes.subarray(at + 1)];
  throw new Error(`${path}: path too long for a tar (at most 255 characters, 100 after its last folder)`);
}
