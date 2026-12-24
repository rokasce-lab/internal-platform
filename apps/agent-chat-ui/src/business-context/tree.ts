// A product's files as folders, for FileTree.

/** `git`: every file under it was sent by a pipeline. Paths are whole; the root's name and path are ''. */
export type Folder = { name: string; path: string; folders: Folder[]; files: string[]; git: boolean };

export const nameOf = (path: string) => path.slice(path.lastIndexOf('/') + 1);

const readmeFirst = (path: string) => (nameOf(path) === 'README.md' ? 0 : 1);

export function folderTree(files: Record<string, { git?: boolean }>): Folder {
  const root: Folder = { name: '', path: '', folders: [], files: [], git: true };
  for (const [path, { git }] of Object.entries(files)) {
    let folder = root;
    folder.git &&= git === true;
    for (const name of path.split('/').slice(0, -1)) {
      let next = folder.folders.find((child) => child.name === name);
      if (!next) {
        next = { name, path: folder.path ? `${folder.path}/${name}` : name, folders: [], files: [], git: true };
        folder.folders.push(next);
      }
      folder = next;
      folder.git &&= git === true;
    }
    folder.files.push(path);
  }
  sort(root);
  return root;
}

function sort(folder: Folder) {
  folder.files.sort((a, b) => readmeFirst(a) - readmeFirst(b) || a.localeCompare(b));
  folder.folders.sort((a, b) => a.name.localeCompare(b.name));
  folder.folders.forEach(sort);
}

/** The files whose path or text has the query in it, whatever the case; all of them for an empty one. */
export function matching(files: Record<string, { text: string }>, query: string): string[] {
  const wanted = query.trim().toLowerCase();
  return Object.keys(files).filter((path) => path.toLowerCase().includes(wanted) || files[path].text.toLowerCase().includes(wanted));
}
