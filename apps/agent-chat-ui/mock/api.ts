// `pnpm mock`: the business-context page (/business-context/) against a made-up business-context-service, to look at it without the service.
// Only in Vite's dev server (`--mode mock`); never in the build. You are signed in as admin@example.com.
import type { ServerResponse } from 'node:http';
import { json } from 'node:stream/consumers';
import type { Plugin } from 'vite';
import { BUILDING, BUILT, FAILED, READY, TEXT, VERSIONS } from '../src/business-context/fixtures';

type Text = { version: string; files: Record<string, { text: string; kind: string; by: string }> };
type Stored = { status: object; versions: typeof VERSIONS; files: Record<string, string> | null; text: Text };

const WHO = 'admin@example.com';

function seed(): Map<string, Stored> {
  const text = (): Text => structuredClone(TEXT);
  return new Map([
    ['acme', { status: READY, versions: structuredClone(VERSIONS), text: text(), files: {
      ...BUILT.files,
      'acme/README.md': '# acme\n\nStart here: brand.md for conventions, then a domain folder.',
      'acme/billings/README.md': 'Billings: payments and refunds.',
      'acme/tables/proj.billing.payments.md': '| column | type |\n| --- | --- |\n| amount | NUMERIC |\n| paid_at | TIMESTAMP |',
    } }],
    ['nordsec-finance', { status: READY, versions: structuredClone(VERSIONS.slice(0, 2)), text: text(), files: {
      'nordsec-finance/brand.md': 'Finance numbers are in EUR unless a column says otherwise.',
      'nordsec-finance/costs/metrics.md': 'Spend = SUM(cost) over the month, VAT excluded.',
    } }],
    ['beta', { status: FAILED, versions: structuredClone(VERSIONS.slice(2)), text: text(), files: null }],
    ['gamma', { status: BUILDING, versions: structuredClone(VERSIONS.slice(1)), text: text(), files: { 'gamma/brand.md': 'Gamma.' } }],
  ]);
}

export function mockApi(): Plugin {
  const products = seed();
  const send = (res: ServerResponse, status: number, body?: unknown) => {
    res.statusCode = status;
    res.setHeader('Content-Type', 'application/json');
    res.end(body === undefined ? undefined : JSON.stringify(body));
  };

  return {
    name: 'mock-business-context-service',
    configureServer(server) {
      // For the sidebar; the chat itself needs the real server.
      server.middlewares.use('/api/conversations', (_, res) => send(res, 200, { email: WHO, isAdmin: true, conversations: [] }));
      server.middlewares.use('/business-context/api/v1', async (req, res) => {
        const [path] = (req.url ?? '/').split('?');
        const route = `${req.method} ${path}`;
        if (route === 'GET /session') return send(res, 200, { name: WHO });
        if (route === 'GET /products') return send(res, 200, { products: [...products.keys()].sort() });

        const uploaded = /^\/products\/([a-z0-9][a-z0-9_-]{0,39})$/.exec(path);
        if (req.method === 'PUT' && uploaded) {
          req.resume(); // the tar.gz isn't read: the mock only records the upload
          const at = new Date().toISOString();
          const made = { id: at.replace(/[-:]|\.\d+/g, '') + '-0000', at, by: WHO, change: 'push: text', rollback_of: null, current: true, restorable: false };
          const kept = products.get(uploaded[1]);
          products.set(uploaded[1], {
            status: BUILDING,
            versions: [made, ...(kept?.versions ?? []).map((old) => ({ ...old, current: false }))],
            files: kept?.files ?? null,
            text: kept?.text ?? { version: made.id, files: {} },
          });
          return send(res, 202, { products: [uploaded[1]], skipped: {} });
        }
        const [, name, rest = '', version] = /^\/products\/([^/]+)(\/status|\/text|\/domains\/[^/]+|\/versions(?:\/([^/]+)\/rollback)?)?$/.exec(path) ?? [];
        const product = name && products.get(decodeURIComponent(name));
        if (!product) return send(res, 404, { detail: `No such product or route: ${route}` });
        if (route.startsWith('GET') && rest === '')
          return product.files
            ? send(res, 200, { product: name, version: 'v1', files: product.files, tables: [] })
            : send(res, 503, { detail: 'no layout' });
        if (route.startsWith('GET') && rest === '/text') return send(res, 200, product.text);
        const files = product.text.files;
        if (route.startsWith('POST') && rest === '/text') {
          const { edits } = (await json(req)) as { edits: Record<string, { was: string | null; now: string | null }> };
          const changed = Object.keys(edits).filter((file) => ![edits[file].was, edits[file].now].includes(files[file]?.text ?? null));
          if (changed.length) return send(res, 409, { detail: `changed meanwhile: ${changed.join(', ')}`, changed });
          for (const [file, { now }] of Object.entries(edits)) {
            if (now === null) delete files[file];
            else files[file] = { text: now, kind: 'page', by: WHO };
          }
          return send(res, 202, { version: product.text.version });
        }
        if (route.startsWith('DELETE') && rest.startsWith('/domains/')) {
          const folder = `${decodeURIComponent(rest.slice('/domains/'.length))}/`;
          for (const file of Object.keys(files)) if (file.startsWith(folder)) delete files[file];
          return send(res, 204);
        }
        if (route.startsWith('GET') && rest === '/status') return send(res, 200, product.status);
        if (route.startsWith('GET') && rest === '/versions') return send(res, 200, { versions: product.versions });
        if (route.startsWith('DELETE') && rest === '') {
          products.delete(decodeURIComponent(name));
          return send(res, 204);
        }
        if (route.startsWith('POST') && version) {
          const made = { id: new Date().toISOString().replace(/[-:]|\.\d+/g, '') + '-0000', at: new Date().toISOString(),
                         by: WHO, change: `rollback to ${version}`, rollback_of: version, current: true, restorable: true };  // prettier-ignore
          product.versions = [made, ...product.versions.map((kept) => ({ ...kept, current: false }))];
          return send(res, 200, made);
        }
        return send(res, 404, { detail: `No route ${route}` });
      });
    },
  };
}
