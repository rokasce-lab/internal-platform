import { Alert } from '@aurora-reactkit/components/alert';
import { Badge } from '@aurora-reactkit/components/badge';
import { Button } from '@aurora-reactkit/components/button';
import { Link } from '@aurora-reactkit/components/link';
import { Modal, ModalContent, ModalFooter, ModalTitle } from '@aurora-reactkit/components/modal';
import { Spinner } from '@aurora-reactkit/components/spinner';
import { Stack } from '@aurora-reactkit/components/stack';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@aurora-reactkit/components/table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@aurora-reactkit/components/tabs';
import { Text } from '@aurora-reactkit/components/text';
import { showToast } from '@aurora-reactkit/components/toast';
import { type RefObject, useContext, useEffect, useRef, useState } from 'react';
import { type Place, go } from './address';
import { type ProductText, type Status, type Version, deleteProduct, rollback, versions } from './api';
import { STATE_BADGE } from './badges';
import type { Edits } from './drafts';
import { Files } from './Files';
import { UploadDialog } from './Upload';
import { type Loaded, SignedOutContext, failure, useLoad } from './useLoad';
import { useStatus } from './useStatus';
import { when } from './when';

/** One product: its build status, its versions (roll back), its files (edit them); delete it. It keeps `unsaved` saying
 * whether an edit isn't saved. */
export function Product({ place, unsaved }: { place: Place; unsaved: RefObject<boolean> }) {
  const name = place.product;
  const status = useStatus(name);
  const signedOut = useContext(SignedOutContext);
  const [deleting, setDeleting] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [round, setRound] = useState(0); // a new one after an upload or a build: the tabs load again
  const [busy, setBusy] = useState(false);
  const [edits, setEdits] = useState<Edits>({}); // here, so that other tabs and a reload of the text don't lose them
  const text = useRef<ProductText>(undefined); // as last loaded: the Files tab shows it at once, and when it can't load
  const pending = Object.keys(edits).length > 0;
  useEffect(() => {
    unsaved.current = pending;
    return () => {
      unsaved.current = false;
    };
  }, [pending, unsaved]);

  // Another state, or another build: the versions and the built files aren't what they were.
  const build = status.data && `${status.data.state} ${status.data.built_at}`;
  const seen = useRef(build);
  useEffect(() => {
    if (seen.current && build && seen.current !== build) setRound((n) => n + 1);
    seen.current = build ?? seen.current;
  }, [build]);

  const files = useRef<Place>({ product: name, tab: 'files' }); // the file last open: other tabs come back to it
  if (place.tab === 'files' || place.tab === 'built') files.current = place;

  function changed() {
    setRound((n) => n + 1);
    status.reload();
  }

  async function remove() {
    setBusy(true);
    try {
      await deleteProduct(name);
      showToast({ heading: `${name} deleted` });
      unsaved.current = false; // they went with the product
      window.location.hash = '#/';
    } catch (error) {
      const message = failure(error, signedOut);
      if (message) showToast({ heading: `Couldn't delete ${name}`, subheading: message });
      setBusy(false);
    }
  }

  return (
    <Stack gap="gap-6">
      <Link href="#/">All products</Link>
      <div className="flex w-full flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <Text tag="h2" variant="headingMd" className="break-anywhere">
            {name}
          </Text>
          {status.data && (
            <Badge variant={STATE_BADGE[status.data.state]} appearance="subtle" className="shrink-0">
              {status.data.state}
            </Badge>
          )}
        </div>
        <div className="flex flex-wrap gap-3">
          <Button variant="accent" onClick={() => setUploading(true)}>
            Upload files
          </Button>
          <Button variant="critical" appearance="outline" onClick={() => setDeleting(true)}>
            Delete product
          </Button>
        </div>
      </div>
      <UploadDialog
        product={name}
        open={uploading}
        onOpenChange={setUploading}
        onUploaded={() => {
          setUploading(false);
          changed();
        }}
      />
      {status.data?.state === 'waiting' && status.data.built_at && (
        <Alert
          variant="warning"
          heading="Nothing left to build. Claude still reads the last build: delete the product to remove it."
          headingLevel="none"
        />
      )}
      <Tabs
        value={place.tab === 'built' ? 'files' : place.tab}
        onChange={(tab) => go(tab === 'files' ? files.current : { product: name, tab: tab as Place['tab'] })}
        variant="underline"
        className="w-full"
      >
        <TabsList>
          <TabsTrigger value="status">Status</TabsTrigger>
          <TabsTrigger value="versions">Versions</TabsTrigger>
          <TabsTrigger value="files">Files</TabsTrigger>
        </TabsList>
        <TabsContent value="status">
          <StatusTab status={status} />
        </TabsContent>
        <TabsContent value="versions">
          <VersionsTab name={name} round={round} onRolledBack={changed} />
        </TabsContent>
        <TabsContent value="files">
          <Files place={place} round={round} edits={edits} onEdits={setEdits} text={text} onChanged={changed} />
        </TabsContent>
      </Tabs>
      <Modal open={deleting} onOpenChange={setDeleting}>
        <ModalContent size="md" closeButtonAriaLabel="Close">
          <ModalTitle>{`Delete ${name}?`}</ModalTitle>
          <Text variant="bodyMd">
            Removes its text, dbt files, builds and versions at once. Its pipelines can push it again.
          </Text>
          <ModalFooter>
            <Button variant="neutral" appearance="outline" onClick={() => setDeleting(false)}>
              Cancel
            </Button>
            <Button variant="critical" loading={busy} onClick={remove}>
              Delete
            </Button>
          </ModalFooter>
        </ModalContent>
      </Modal>
    </Stack>
  );
}

function StatusTab({ status: loaded }: { status: Loaded<Status> }) {
  if (loaded.error) return <Alert variant="critical" heading="Can't read the status" description={loaded.error.message} />;
  if (!loaded.data) return <Spinner />;
  const { reason, built_at } = loaded.data;
  return (
    <Stack gap="gap-3" className="pt-4">
      {reason && <Text variant="bodyMd">{reason}</Text>}
      <Text variant="bodySm" className="text-secondary">{`Last passing build: ${when(built_at)}`}</Text>
    </Stack>
  );
}

function VersionsTab({ name, round, onRolledBack }: { name: string; round: number; onRolledBack: () => void }) {
  const signedOut = useContext(SignedOutContext);
  const loaded = useLoad(() => versions(name), [name, round]);
  const [chosen, setChosen] = useState<Version | null>(null);
  const [busy, setBusy] = useState(false);

  async function rollBack() {
    if (!chosen) return;
    setBusy(true);
    try {
      await rollback(name, chosen.id);
      showToast({ heading: `${name} rolled back to ${chosen.id}` });
      setChosen(null);
      onRolledBack();
    } catch (error) {
      const message = failure(error, signedOut);
      if (message) showToast({ heading: "Couldn't roll back", subheading: message });
    } finally {
      setBusy(false);
    }
  }

  if (loaded.error) return <Alert variant="critical" heading="Can't list the versions" description={loaded.error.message} />;
  if (!loaded.data) return <Spinner />;
  return (
    <Stack gap="gap-4" className="pt-4">
      <Table tableTitle="Versions, newest first (kept 90 days)">
        <TableHeader>
          <TableHead>When</TableHead>
          <TableHead>By</TableHead>
          <TableHead>Change</TableHead>
          <TableHead>Version</TableHead>
        </TableHeader>
        <TableBody>
          {loaded.data.map((version) => (
            <TableRow key={version.id}>
              <TableCell>{when(version.at)}</TableCell>
              <TableCell>{version.by || '—'}</TableCell>
              <TableCell>{version.change}</TableCell>
              <TableCell>
                {version.current ? (
                  <Badge variant="accent" appearance="subtle">
                    current
                  </Badge>
                ) : version.restorable ? (
                  <Button variant="neutral" appearance="outline" size="sm" onClick={() => setChosen(version)}>
                    Roll back
                  </Button>
                ) : (
                  <Text variant="bodySm" className="text-secondary">
                    no passing build
                  </Text>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <Modal open={chosen !== null} onOpenChange={(open) => !open && setChosen(null)}>
        <ModalContent size="md" closeButtonAriaLabel="Close">
          <ModalTitle>{`Roll ${name} back to ${chosen?.id}?`}</ModalTitle>
          <Text variant="bodyMd">
            Its input and build serve again at once, with no model call, as a new version. If the instructions or the
            model changed since, a rebuild follows.
          </Text>
          <ModalFooter>
            <Button variant="neutral" appearance="outline" onClick={() => setChosen(null)}>
              Cancel
            </Button>
            <Button variant="accent" loading={busy} onClick={rollBack}>
              Roll back
            </Button>
          </ModalFooter>
        </ModalContent>
      </Modal>
    </Stack>
  );
}
