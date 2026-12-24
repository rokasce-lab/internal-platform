import { Alert } from '@aurora-reactkit/components/alert';
import { Button } from '@aurora-reactkit/components/button';
import { Spinner } from '@aurora-reactkit/components/spinner';
import { Stack } from '@aurora-reactkit/components/stack';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@aurora-reactkit/components/tabs';
import { Text } from '@aurora-reactkit/components/text';
import { showToast } from '@aurora-reactkit/components/toast';
import { type ReactNode, type RefObject, useEffect, useMemo, useState } from 'react';
import { type Place, go, hashOf } from './address';
import { ApiError, type ProductText, built, productText } from './api';
import { DeleteDomain } from './DeleteDomain';
import { type Edits, afterSave, domainOf, edited, saved, settled, without, withoutDomain } from './drafts';
import { FileTree, type Item } from './FileTree';
import { FileHead, FileView, Source } from './FileView';
import { NewFile } from './NewFile';
import { Review } from './Review';
import { useLoad } from './useLoad';

type Props = {
  place: Place;
  round: number;
  edits: Edits;
  onEdits: (change: (edits: Edits) => Edits) => void;
  /** The team's text as last loaded, kept while this tab isn't open. */
  text: RefObject<ProductText | undefined>;
  /** The product's text is another one now: a build follows. */
  onChanged: () => void;
};

/** The Files tab: the team's text as it was sent, and what the build made of it for Claude. */
export function Files(props: Props) {
  const { product, tab } = props.place;
  return (
    <Tabs value={tab === 'built' ? 'built' : 'files'} onChange={(view) => go({ product, tab: view as Place['tab'] })} className="relative w-full pt-2">
      <TabsList>
        <TabsTrigger value="files">Team’s text</TabsTrigger>
        <TabsTrigger value="built">What Claude reads</TabsTrigger>
      </TabsList>
      <TabsContent value="files">
        <TeamText {...props} />
      </TabsContent>
      <TabsContent value="built">
        <Built {...props} />
      </TabsContent>
    </Tabs>
  );
}

function TeamText({ place, round, edits, onEdits, text, onChanged }: Props) {
  const { product, path } = place;
  const loaded = useLoad(() => productText(product), [product, round], text.current);
  const [dialog, setDialog] = useState<'new' | 'review' | { domain: string }>();
  const files = loaded.data?.files;
  useEffect(() => {
    text.current = loaded.data;
  }, [loaded.data, text]);
  useEffect(() => {
    if (files) onEdits((before) => settled(before, files));
  }, [files, onEdits]);
  const items = useMemo(() => itemsOf(files ?? {}, edits), [files, edits]);
  const domains = useMemo(() => [...new Set(Object.keys(files ?? {}).flatMap((stored) => domainOf(stored) ?? []))], [files]);

  const unsaved = Object.keys(edits).length;
  useEffect(() => {
    if (!unsaved) setDialog((shown) => (shown === 'review' ? undefined : shown)); // all discarded
  }, [unsaved]);

  if (!files)
    return loaded.error ? <Alert variant="critical" heading="Can't read the text" description={loaded.error.message} /> : <Spinner />;
  const open = (to?: string) => go({ product, tab: 'files', path: to });
  return (
    <Stack gap="gap-3">
      {loaded.error && <Alert variant="critical" heading="Can't read the text" description={loaded.error.message} />}
      {/* Beside the views' tabs where there is room. */}
      <div className="flex w-full items-center justify-end gap-3 min-[900px]:absolute min-[900px]:end-0 min-[900px]:top-2 min-[900px]:w-auto">
        {unsaved > 0 && <Text variant="bodySm">{`${unsaved} unsaved`}</Text>}
        <Button variant="neutral" appearance="outline" size="sm" onClick={() => setDialog('new')}>
          New file
        </Button>
        {unsaved > 0 && (
          <Button variant="accent" size="sm" onClick={() => setDialog('review')}>
            Review
          </Button>
        )}
      </div>
      {Object.keys(items).length === 0 ? (
        <Text variant="bodyMd">No text yet.</Text>
      ) : (
        <Panes place={place} items={items} domains={domains} onDeleteDomain={(domain) => setDialog({ domain })}>
          {path !== undefined && items[path] && (
            <FileView
              key={path}
              path={path}
              file={files[path]}
              edit={edits[path]}
              onText={(text) => onEdits((before) => edited(before, path, files[path]?.text ?? null, text))}
              onUndo={() => onEdits((before) => without(before, path))}
            />
          )}
        </Panes>
      )}
      {dialog === 'new' && (
        <NewFile
          folder={path?.slice(0, path.lastIndexOf('/') + 1) ?? ''}
          taken={Object.keys(items)}
          onClose={() => setDialog(undefined)}
          onCreate={(created) => {
            setDialog(undefined);
            onEdits((before) => edited(before, created, null, ''));
            open(created);
          }}
        />
      )}
      {dialog === 'review' && unsaved > 0 && (
        <Review
          product={product}
          files={files}
          edits={edits}
          onEdits={onEdits}
          onStale={loaded.reload}
          onClose={() => setDialog(undefined)}
          onSaved={(sent) => {
            const after = saved(files, sent);
            loaded.put({ version: '', files: after }); // so that the old text doesn't flash up until the reload
            onEdits((before) => afterSave(before, sent)); // Back can leave the dialog, and more be typed, meanwhile
            if (path !== undefined && !after[path] && window.location.hash === hashOf(place)) open();
            showToast({ heading: 'Saved, building' });
            onChanged();
          }}
        />
      )}
      {typeof dialog === 'object' && (
        <DeleteDomain
          product={product}
          domain={dialog.domain}
          files={files}
          edits={edits}
          onClose={() => setDialog(undefined)}
          onDeleted={() => {
            setDialog(undefined);
            onEdits((before) => withoutDomain(before, dialog.domain));
            if (path !== undefined && domainOf(path) === dialog.domain) open();
            onChanged();
          }}
        />
      )}
    </Stack>
  );
}

/** What the tree lists: the saved files as they read with the edits, and the new ones. */
function itemsOf(files: ProductText['files'], edits: Edits): Record<string, Item> {
  const items: Record<string, Item> = {};
  for (const [path, { text, kind }] of Object.entries(files)) {
    const edit = edits[path];
    items[path] = { text: edit?.now ?? text, git: kind === 'pipeline', mark: edit && (edit.now === null ? 'deleted' : 'edited') };
  }
  for (const [path, { now }] of Object.entries(edits)) if (!items[path] && now !== null) items[path] = { text: now, mark: 'new' };
  return items;
}

function Built({ place, round }: Props) {
  const loaded = useLoad(() => built(place.product), [place.product, round]);
  const files = loaded.data?.files;
  const items = useMemo(() => Object.fromEntries(Object.entries(files ?? {}).map(([path, text]) => [path, { text }])), [files]);
  if (loaded.error instanceof ApiError && loaded.error.status === 503)
    return <Alert variant="warning" heading="No build has passed yet" description={loaded.error.message} />;
  return (
    <Stack gap="gap-3">
      {loaded.error && <Alert variant="critical" heading="Can't read the build" description={loaded.error.message} />}
      {!files && !loaded.error && <Spinner />}
      {files && (
        <Panes place={place} items={items}>
          {place.path !== undefined && files[place.path] !== undefined && (
            <Stack gap="gap-3">
              <FileHead path={place.path} />
              <Source text={files[place.path]} />
            </Stack>
          )}
        </Panes>
      )}
    </Stack>
  );
}

/** The files on the left, the open one on the right; one above the other on a narrow screen. */
function Panes({
  place,
  items,
  children,
  ...domains
}: {
  place: Place;
  items: Record<string, Item>;
  children: ReactNode;
  domains?: string[];
  onDeleteDomain?: (domain: string) => void;
}) {
  return (
    <div className="grid w-full items-start gap-6 min-[900px]:grid-cols-[280px_minmax(0,1fr)]">
      <div className="flex max-h-[40vh] min-w-0 min-[900px]:sticky min-[900px]:top-4 min-[900px]:max-h-[calc(100vh-2rem)] [&>nav]:flex-1">
        <FileTree files={items} open={place.path} hrefOf={(path) => hashOf({ ...place, path })} {...domains} />
      </div>
      <div className="min-w-0">
        {children || <Text variant="bodyMd">{place.path === undefined ? 'Choose a file.' : `No file ${place.path}.`}</Text>}
      </div>
    </div>
  );
}
