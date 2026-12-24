import { Button } from '@aurora-reactkit/components/button';
import { Modal, ModalContent, ModalFooter, ModalTitle } from '@aurora-reactkit/components/modal';
import { Text } from '@aurora-reactkit/components/text';

/** Asks before unsaved text is lost. Closing it any other way than `action` keeps the text. */
export function Confirm({
  title,
  text,
  action,
  keep = 'Cancel',
  onConfirm,
  onClose,
}: {
  title: string;
  text: string;
  action: string;
  keep?: string;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Modal open onOpenChange={(open) => !open && onClose()}>
      <ModalContent size="md" closeButtonAriaLabel="Close">
        <ModalTitle>{title}</ModalTitle>
        <Text variant="bodyMd">{text}</Text>
        <ModalFooter>
          <Button variant="neutral" appearance="outline" onClick={onClose}>
            {keep}
          </Button>
          <Button variant="critical" onClick={onConfirm}>
            {action}
          </Button>
        </ModalFooter>
      </ModalContent>
    </Modal>
  );
}
