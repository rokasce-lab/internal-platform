import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';
import { mockApi } from './mock/api';

// In development the API is the server of apps/agent-chat, run beside this. `pnpm mock` needs no server, and shows the
// business-context page with made-up products (mock/api.ts).
const SERVER = 'http://localhost:3000';

export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss(), ...(mode === 'mock' ? [mockApi()] : [])],
  server: { proxy: mode === 'mock' ? undefined : { '/api': SERVER, '/business-context/api': SERVER } },
  test: { environment: 'jsdom', setupFiles: ['./src/test-setup.ts'] },
}));
