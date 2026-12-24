import { Alert } from '@aurora-reactkit/components/alert';
import { Button } from '@aurora-reactkit/components/button';
import { Link } from '@aurora-reactkit/components/link';
import { Modal, ModalContent, ModalFooter, ModalTitle } from '@aurora-reactkit/components/modal';
import { Stack } from '@aurora-reactkit/components/stack';
import { Text } from '@aurora-reactkit/components/text';
import { memo, useMemo, useState } from 'react';
import { ApiError, SignedOut, type TextFile, saveText } from './api';
import { type Line, lineDiff } from './diff';
import { type Edit, type Edits, conflicts, without } from './drafts';
import { MONO, NEXT_PUSH } from './FileView';
import { SIGN_IN } from './useLoad';

type Props = {
  product: string;
  files: Record<string, TextFile>;
  edits: Edits;
  onEdits: (change: (edits: Edits) => Edits) => void;
  /** With the edits it saved. */
  onSaved: (sent: Edits) => void;
  /** The service knows a newer text than `files`. */
  onStale: () => void;
  onClose: () => void;
};

/** What saving would change, file by file, and the clashes to settle first. Nothing here is lost by a failed save. */
export function Review({ product, files, edits, onEdits, onSaved, onStale, onClose }: Props) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Error>();
  const paths = Object.keys(edits).sort();
  const clashes = conflicts(edits, files);
  const taken = paths.filter((path) => files[path]?.kind === 'pipeline' && edits[path].now !== null);

  async function save() {
    setBusy(true);
    setProblem(undefined);
    try {
      await saveText(product, edits);
      onSaved(edits);
    } catch (error) {
      setProblem(error as Error);
      if (error instanceof ApiError && error.status < 500) onStale();
      setBusy(false);
    }
  }
  const change = (to: (before: Edits) => Edits) => {
    setProblem(undefined);
    onEdits(to);
  };

  return (
    <Modal open onOpenChange={(open) => !open && !busy && onClose()}>
      <ModalContent closeButtonAriaLabel="Close" contentClassName="md:data-[size=lg]:max-w-4xl">
        <ModalTitle>Review changes</ModalTitle>
        <div className="flex max-h-[60vh] flex-col gap-6 overflow-y-auto">
          {paths.map((path) => (
            <Change
              key={path}
              path={path}
              edit={edits[path]}
              file={files[path]}
              clash={clashes.includes(path)}
              taken={taken.includes(path)}
              busy={busy}
              onKeep={() => change((before) => ({ ...before, [path]: { ...before[path], was: files[path]?.text ?? null } }))}
              onDiscard={() => change((before) => without(before, path))}
            />
          ))}
        </div>
        {problem instanceof SignedOut ? (
          <Alert variant="warning" heading="You’re signed out. Sign in in another tab, then save again." headingLevel="none">
            <Link href={SIGN_IN} target="_blank" className="shrink-0 self-center px-4">
              Sign in
            </Link>
          </Alert>
        ) : (
          problem && <Alert variant="critical" heading="Not saved" headingLevel="none" description={problem.message} />
        )}
        <ModalFooter>
          <Button variant="neutral" appearance="outline" disabled={busy} onClick={onClose}>
            Keep editing
          </Button>
          <Button variant="accent" loading={busy} disabled={clashes.length + taken.length > 0} onClick={save}>
            {paths.length === 1 ? 'Save 1 file' : `Save ${paths.length} files`}
          </Button>
        </ModalFooter>
      </ModalContent>
    </Modal>
  );
}

function Change({
  path,
  edit,
  file,
  clash,
  taken,
  busy,
  onKeep,
  onDiscard,
}: {
  path: string;
  edit: Edit;
  file?: TextFile;
  clash: boolean;
  taken: boolean;
  busy: boolean;
  onKeep: () => void;
  onDiscard: () => void;
}) {
  const settle = clash && !taken;
  return (
    <section aria-label={path} className="flex flex-col gap-2">
      <Stack direction="horizontal" align={['center']} justify="between" gap="gap-3">
        <Text tag="h3" variant="bodyMdMedium" className="break-anywhere">
          {path}
        </Text>
        {!settle && (
          <Button variant="neutral" appearance="outline" size="sm" aria-label={`Discard ${path}`} disabled={busy} onClick={onDiscard}>
            Discard
          </Button>
        )}
      </Stack>
      {taken && (
        <Text variant="bodySm">
          Uploaded via GitLab meanwhile, so it can’t be saved here. Your whole text is still in the file: copy it there, then discard
          it.
        </Text>
      )}
      {settle && (
        <>
          <Text variant="bodySm">Someone changed this file while you edited it. Which text stays?</Text>
          <Text tag="h4" variant="bodySmMedium">
            Saved meanwhile
          </Text>
          <Lines was={edit.was} now={file?.text ?? null} deleted="The file was deleted." />
          <Text tag="h4" variant="bodySmMedium">
            Yours
          </Text>
        </>
      )}
      <Lines was={edit.was} now={edit.now} deleted="Deleted when you save." />
      {edit.now === null && file?.kind === 'pipeline' && <Text variant="bodySm">{NEXT_PUSH}</Text>}
      {settle && (
        <Stack direction="horizontal" gap="gap-3">
          <Button variant="neutral" appearance="outline" size="sm" disabled={busy} onClick={onKeep}>
            Keep mine
          </Button>
          <Button variant="neutral" appearance="outline" size="sm" disabled={busy} onClick={onDiscard}>
            Use the saved one
          </Button>
        </Stack>
      )}
    </section>
  );
}

const LOOK: Record<Line['kind'], { sign: string; className: string }> = {
  same: { sign: '  ', className: '' },
  added: { sign: '+ ', className: 'bg-success-subtle' },
  removed: { sign: '- ', className: 'bg-critical-subtle' },
  gap: { sign: '… ', className: 'text-tertiary' },
};

/** The lines that differ, or that the file goes. */
const Lines = memo(function Lines({ was, now, deleted }: { was: string | null; now: string | null; deleted: string }) {
  const lines = useMemo(() => (now === null ? [] : lineDiff(was ?? '', now)), [was, now]);
  if (now === null) return <Text variant="bodySm">{deleted}</Text>;
  if (lines.length === 0) return <Text variant="bodySm">An empty file.</Text>;
  return (
    <div className="bodySm whitespace-pre-wrap break-anywhere rounded-md bg-secondary py-2" style={MONO}>
      {lines.map(({ kind, text }, at) => (
        <div key={at} className={`px-3 ${LOOK[kind].className}`}>
          {LOOK[kind].sign + text}
        </div>
      ))}
    </div>
  );
});
