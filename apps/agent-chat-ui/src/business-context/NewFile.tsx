import { Button } from '@aurora-reactkit/components/button';
import { Form } from '@aurora-reactkit/components/form';
import { FormControl, FormField, FormLabel, FormMessage } from '@aurora-reactkit/components/form-field';
import { Input } from '@aurora-reactkit/components/input';
import { Modal, ModalContent, ModalFooter, ModalTitle } from '@aurora-reactkit/components/modal';
import { type FormEvent, useState } from 'react';
import { nameProblem } from './drafts';

/** Asks for a new file's path, starting in `folder` ('' or 'billings/'); the file is saved with the other edits. */
export function NewFile({
  folder,
  taken,
  onCreate,
  onClose,
}: {
  folder: string;
  taken: string[];
  onCreate: (path: string) => void;
  onClose: () => void;
}) {
  const [typed, setTyped] = useState(folder);
  const path = typed.trim();
  const problem = nameProblem(path, taken);

  function create(event: FormEvent) {
    event.preventDefault();
    if (!problem) onCreate(path);
  }

  return (
    <Modal open onOpenChange={(open) => !open && onClose()}>
      <ModalContent size="md" closeButtonAriaLabel="Close">
        <ModalTitle>New file</ModalTitle>
        <Form onSubmit={create}>
          <FormField error={path === '' || path.endsWith('/') ? undefined : problem}>
            <FormLabel>Path</FormLabel>
            <FormControl>
              <Input value={typed} onChange={(event) => setTyped(event.target.value)} autoComplete="off" spellCheck={false} />
            </FormControl>
            <FormMessage>Such as billings/metrics.md. The first folder is the domain; without one, the file is about the whole product.</FormMessage>
          </FormField>
          <ModalFooter>
            <Button variant="neutral" appearance="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="accent" disabled={problem !== undefined}>
              Create
            </Button>
          </ModalFooter>
        </Form>
      </ModalContent>
    </Modal>
  );
}
