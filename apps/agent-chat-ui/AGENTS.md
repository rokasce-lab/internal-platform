# agent-chat-ui

All the pages of internal-platform: one React single-page app on Aurora ReactKit, served by `apps/agent-chat`. `src/App.tsx`
picks the page from the address; `src/Sidebar.tsx` is the menu on every page. A new page needs an entry in both, and a
route for its address in the server's `entrypoints/pages.py`.

`src/business-context/` is the admin page of business-context-service (its own repo, a separate service). It calls the
service at `/business-context/api/v1`; agent-chat passes that on and says who is asking.
- What is open is in the address (`address.ts`): `#/products/<product>`, then `/versions`, `/files/<path>` (the team's text)
  or `/built/<path>` (what Claude reads). Links and Back work, so open a place with `go`, not with state.
- Unsaved edits live in `Product.tsx`, so tabs, uploads and reloads don't lose them; `drafts.ts` is their logic, `Review.tsx`
  the diff, the clashes and the save. While there are some, `BusinessContext.tsx` asks before leaving the product, and a
  401 shows a notice instead of leaving for `/login`.
- A file is `page` (a person sent it: editable) or `pipeline` (read-only here, but it can be deleted). People read
  "GitLab", the code says "pipeline". The service enforces it; the page only shows it.

## UI

This app uses Aurora ReactKit (`@aurora-reactkit/components` and `@aurora-reactkit/foundations`).
Build UI from its components. Never hand-roll an element ReactKit provides or add another UI library.
Import from the package, preferably by subpath: `import { Button } from '@aurora-reactkit/components/button'`.
Never import from a relative path into the library.
Before writing UI, read `node_modules/@aurora-reactkit/components/AGENTS.md`.

A component newly used needs its `@source` line in `src/index.css`.

Traps found by looking at the page (the tests run in jsdom and can't see layout):
- `TableHeader` makes its own row: put `TableHead`s straight in it, no `TableRow`.
- A `Stack` is always full width and full height, and left-aligns its children (they don't stretch): give `w-full` to a
  child that must fill the width (`Tabs`), and `shrink-0` to one that must not be squeezed by a sibling `Stack`.
- The text size utilities (`bodySm`) set the font too, and beat a font class: monospace goes in `style` (`MONO` in
  `FileView.tsx`).

## Rules

- Every call to the service is in `src/business-context/api.ts`; uploads are a tar.gz built in the browser (`src/business-context/tar.ts`). agent-chat signs people in with
  its own HttpOnly cookie: the page never sees a token or a password.
- A 401 anywhere means nobody is signed in: `useLoad` and `failure` (in `src/business-context/useLoad.ts`), like `call`
  in `src/api.ts`, leave for `/login` (with unsaved edits, business context says so instead). A 403 on `/session` means not an admin; never send that one to sign in, or it loops.
- Tests: Vitest and Testing Library, queried by role and label; the service is stubbed at fetch (`src/business-context/testing.ts`).
  A React warning (bad nesting, a missing key) fails the test.
- `pnpm test`, `pnpm typecheck` and `pnpm build` pass before a commit.
