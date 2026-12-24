import { Alert } from '@aurora-reactkit/components/alert';
import { Button } from '@aurora-reactkit/components/button';
import { FormControl, FormField, FormLabel, FormMessage } from '@aurora-reactkit/components/form-field';
import { Input } from '@aurora-reactkit/components/input';
import { Modal, ModalContent, ModalFooter, ModalTitle } from '@aurora-reactkit/components/modal';
import { Stack } from '@aurora-reactkit/components/stack';
import { Text } from '@aurora-reactkit/components/text';
import { showToast } from '@aurora-reactkit/components/toast';
import { type ChangeEvent, useContext, useEffect, useId, useState } from 'react';
import { upload } from './api';
import { tarGz, uploadPath } from './tar';
import { SignedOutContext, failure } from './useLoad';

// The service's product names (config.py NAME).
const NAME = /^[a-z0-9][a-z0-9_-]{0,39}$/;
// Not in React's types; the browser's folder picker.
const FOLDER = { webkitdirectory: '' } as Record<string, string>;

/** Uploads picked files, or a folder, into `product` as one tar.gz; without `product`, into a new one named here, which
 * mustn't be one of `taken` (an upload to an existing name would change that product). */
export function UploadDialog({
  product,
  taken = [],
  open,
  onOpenChange,
  onUploaded,
}: {
  product?: string;
  taken?: string[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onUploaded: (name: string) => void;
}) {
  const signedOut = useContext(SignedOutContext);
  const [name, setName] = useState(product ?? '');
  const [files, setFiles] = useState<File[]>([]);
  const [problem, setProblem] = useState<string>();
  const [busy, setBusy] = useState(false);
  const filesId = useId();
  const folderId = useId();
  const badName =
    name !== '' && !NAME.test(name)
      ? 'Lowercase letters, digits, - and _, up to 40.'
      : !product && taken.includes(name)
        ? `${name} already exists: open it and upload there.`
        : undefined;

  // Each opening starts afresh: files picked and then cancelled are never sent later.
  useEffect(() => {
    if (!open) return;
    setFiles([]);
    setProblem(undefined);
    if (!product) setName('');
  }, [open, product]);
  const pick = (event: ChangeEvent<HTMLInputElement>) => setFiles([...(event.target.files ?? [])]);

  async function send() {
    setBusy(true);
    setProblem(undefined);
    try {
      const archive = await tarGz(
        await Promise.all(files.map(async (file) => ({ path: uploadPath(file), data: new Uint8Array(await file.arrayBuffer()) }))),
      );
      const { skipped } = await upload(name, archive);
      const left = Object.entries(skipped).map(([path, reason]) => `${path}: ${reason}`);
      showToast({ heading: `${name}: uploaded, building`, subheading: left.length ? `Skipped ${left.join('; ')}` : undefined });
      setFiles([]);
      onUploaded(name);
    } catch (error) {
      const message = failure(error, signedOut);
      if (message) setProblem(message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} onOpenChange={onOpenChange}>
      <ModalContent size="md" closeButtonAriaLabel="Close">
        <ModalTitle>{product ? `Upload files to ${product}` : 'New product'}</ModalTitle>
        <Stack gap="gap-4">
          <Text variant="bodyMd">
            Text files (.md, .txt, .json) are added to the product’s text; one at a path already there replaces it,
            except files uploaded via GitLab. A build follows, and the upload is a new version you can roll back.
          </Text>
          {!product && (
            <FormField error={badName}>
              <FormLabel>Name</FormLabel>
              <FormControl>
                <Input value={name} onChange={(event) => setName(event.target.value)} />
              </FormControl>
              <FormMessage />
            </FormField>
          )}
          {/* No file picker in the kit: the browser's own, labelled by the kit's FormLabel (FormControl would hand it
              the kit's `error` prop). */}
          <FormField>
            <FormLabel htmlFor={filesId}>Files</FormLabel>
            <input id={filesId} type="file" multiple onChange={pick} className="bodySm" />
          </FormField>
          <FormField>
            <FormLabel htmlFor={folderId}>Or a folder (its own name is left out of the paths)</FormLabel>
            <input id={folderId} type="file" {...FOLDER} onChange={pick} className="bodySm" />
          </FormField>
          <Text variant="bodySm" className="text-secondary">{`${files.length} file${files.length === 1 ? '' : 's'} chosen`}</Text>
          {problem && <Alert variant="critical" heading="Not uploaded" description={problem} />}
        </Stack>
        <ModalFooter>
          <Button variant="neutral" appearance="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button variant="accent" loading={busy} disabled={!files.length || !NAME.test(name) || badName !== undefined} onClick={send}>
            Upload
          </Button>
        </ModalFooter>
      </ModalContent>
    </Modal>
  );
}
