import { Alert } from '@aurora-reactkit/components/alert';
import { Button } from '@aurora-reactkit/components/button';
import { Modal, ModalContent, ModalFooter, ModalTitle } from '@aurora-reactkit/components/modal';
import { Text } from '@aurora-reactkit/components/text';
import { showToast } from '@aurora-reactkit/components/toast';
import { useContext, useState } from 'react';
import { type TextFile, deleteDomain } from './api';
import { type Edits, domainOf } from './drafts';
import { NEXT_PUSH } from './FileView';
import { SignedOutContext, failure } from './useLoad';

/** Deletes a domain's files and its description: at once, not with the other edits, as deleting the product does. */
export function DeleteDomain({
  product,
  domain,
  files,
  edits,
  onDeleted,
  onClose,
}: {
  product: string;
  domain: string;
  files: Record<string, TextFile>;
  edits: Edits;
  onDeleted: () => void;
  onClose: () => void;
}) {
  const signedOut = useContext(SignedOutContext);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string>();
  const stored = Object.keys(files).filter((path) => domainOf(path) === domain);
  const unsaved = Object.keys(edits).filter((path) => domainOf(path) === domain).length;
  const going = stored.length === 1 ? 'Its file goes at once, as a new version.' : `Its ${stored.length} files go at once, as a new version.`;

  async function remove() {
    setBusy(true);
    try {
      await deleteDomain(product, domain);
      showToast({ heading: `${domain} deleted` });
      onDeleted();
    } catch (error) {
      setProblem(failure(error, signedOut) ?? undefined);
      setBusy(false);
    }
  }

  return (
    <Modal open onOpenChange={(open) => !open && onClose()}>
      <ModalContent size="md" closeButtonAriaLabel="Close">
        <ModalTitle>{`Delete ${domain}?`}</ModalTitle>
        <Text variant="bodyMd">
          {going + (unsaved === 0 ? '' : unsaved === 1 ? ' 1 has unsaved edits.' : ` ${unsaved} have unsaved edits.`)}
        </Text>
        {stored.some((path) => files[path].kind === 'pipeline') && <Text variant="bodyMd">{NEXT_PUSH}</Text>}
        {problem && <Alert variant="critical" heading={`Couldn't delete ${domain}`} headingLevel="none" description={problem} />}
        <ModalFooter>
          <Button variant="neutral" appearance="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="critical" loading={busy} onClick={remove}>
            Delete
          </Button>
        </ModalFooter>
      </ModalContent>
    </Modal>
  );
}
