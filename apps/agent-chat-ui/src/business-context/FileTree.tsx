import { Button } from '@aurora-reactkit/components/button';
import { Input } from '@aurora-reactkit/components/input';
import { Link } from '@aurora-reactkit/components/link';
import { Text } from '@aurora-reactkit/components/text';
import { type ReactNode, useEffect, useMemo, useState } from 'react';
import { type Folder, folderTree, matching, nameOf } from './tree';

export type Item = { text: string; git?: boolean; mark?: 'new' | 'edited' | 'deleted' };

/** A product's files in folders, with a search of their paths and texts. A file is a link: each has its address. An open
 * folder that is one of `domains` can be deleted. */
export function FileTree({
  files,
  open,
  hrefOf,
  domains = [],
  onDeleteDomain,
}: {
  files: Record<string, Item>;
  open?: string;
  hrefOf: (path: string) => string;
  domains?: string[];
  onDeleteDomain?: (domain: string) => void;
}) {
  const [query, setQuery] = useState('');
  const [toggled, setToggled] = useState<Record<string, boolean>>(() => foldersOf(open)); // folders opened or closed so far
  useEffect(() => setToggled((before) => ({ ...before, ...foldersOf(open) })), [open]);
  const searching = query.trim() !== '';
  const root = useMemo(() => {
    const found = matching(files, query);
    return folderTree(Object.fromEntries(found.map((path) => [path, files[path]])));
  }, [files, query]);
  const isOpen = (folder: Folder) =>
    searching || (toggled[folder.path] ?? (root.folders.length === 1 && root.folders[0] === folder));

  const level = (folder: Folder, inGit: boolean) => (
    <ul className={folder.path ? 'ms-3 border-s border-secondary ps-2' : ''}>
      {folder.files.map((path) => (
        <li key={path}>
          <Link
            variant="neutral"
            href={hrefOf(path)}
            aria-current={path === open ? 'true' : undefined}
            className="flex rounded-xs px-2 py-1 hover:bg-tertiary hover:no-underline aria-[current]:bg-accent-subtle"
          >
            <span className="min-w-0 break-anywhere">{nameOf(path)}</span>
            {files[path].mark ? <Mark>{files[path].mark}</Mark> : files[path].git && !inGit && <Mark>GitLab</Mark>}
          </Link>
        </li>
      ))}
      {folder.folders.map((child) => (
        <li key={child.path}>
          <Button
            variant="neutral"
            appearance="transparent"
            size="sm"
            aria-expanded={isOpen(child)}
            className="bodySmMedium min-h-0 w-full justify-start rounded-xs px-2 py-1 text-start"
            iconStart={<span aria-hidden="true">{isOpen(child) ? '▾' : '▸'}</span>}
            iconEnd={child.git && !inGit ? <Mark>GitLab</Mark> : undefined}
            onClick={() => setToggled((before) => ({ ...before, [child.path]: !isOpen(child) }))}
          >
            {child.name}
          </Button>
          {isOpen(child) && level(child, child.git)}
          {isOpen(child) && domains.includes(child.path) && (
            <Button
              variant="critical"
              appearance="transparent"
              size="sm"
              aria-label={`Delete domain ${child.path}`}
              className="bodyXs ms-3 min-h-0 px-2 py-1"
              onClick={() => onDeleteDomain?.(child.path)}
            >
              Delete domain
            </Button>
          )}
        </li>
      ))}
    </ul>
  );

  return (
    <nav aria-label="Files" className="flex min-w-0 flex-col gap-3">
      <Input aria-label="Search files" placeholder="Search names and text" size="sm" value={query} onChange={(event) => setQuery(event.target.value)} />
      <div className="min-h-0 flex-1 overflow-y-auto">
        {searching && root.files.length + root.folders.length === 0 ? <Text variant="bodySm">No files match.</Text> : level(root, false)}
      </div>
    </nav>
  );
}

/** Every folder above a file, open. */
function foldersOf(path = ''): Record<string, boolean> {
  const steps = path.split('/').slice(0, -1);
  return Object.fromEntries(steps.map((_, n) => [steps.slice(0, n + 1).join('/'), true]));
}

const Mark = ({ children }: { children: ReactNode }) => <span className="bodyXs ms-auto shrink-0 self-center text-tertiary">{children}</span>;
