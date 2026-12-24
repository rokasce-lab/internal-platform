import { Alert } from '@aurora-reactkit/components/alert';
import { Button } from '@aurora-reactkit/components/button';
import { Stack } from '@aurora-reactkit/components/stack';
import { Text } from '@aurora-reactkit/components/text';
import { Textarea } from '@aurora-reactkit/components/textarea';
import { type ReactNode, useState } from 'react';
import { Markdown } from '../Markdown';
import type { TextFile } from './api';
import { Confirm } from './Confirm';
import type { Edit } from './drafts';

export const NEXT_PUSH = 'Still in GitLab? The next push brings it back.';

/** A style, not a class: the kit's text size utilities set the font too, and they win. */
export const MONO = { fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace' };

/** Text as it is stored. No code block in the kit: a pre with its tokens. */
export const Source = ({ text }: { text: string }) => (
  <pre className="bodySm w-full overflow-x-auto whitespace-pre-wrap break-anywhere rounded-md bg-secondary p-3" style={MONO}>
    {text}
  </pre>
);

/** The open file's path, and what can be done with it. */
export const FileHead = ({ path, children }: { path: string; children?: ReactNode }) => (
  <div className="flex min-h-10 w-full flex-wrap items-center justify-between gap-3">
    <Text tag="h3" variant="bodyMdMedium" className="min-w-0 break-anywhere">
      {path}
    </Text>
    <div className="flex gap-2">{children}</div>
  </div>
);

/** A pipeline is known by its repo (`group/repo@main`), or only by the name of the token it used. */
const sentBy = (by: string) =>
  by.includes('/') ? `Sent by ${by}. Change it there` : `${by && `Sent with ${by}. `}Change it in its repo`;

/** One of the team's files: an editor, unless a pipeline sent it. `file` is what is saved, none for a new one; `edit`
 * what isn't yet. `onText(null)` deletes. */
export function FileView({
  path,
  file,
  edit,
  onText,
  onUndo,
}: {
  path: string;
  file?: TextFile;
  edit?: Edit;
  onText: (text: string | null) => void;
  onUndo: () => void;
}) {
  const [preview, setPreview] = useState(false);
  const [asking, setAsking] = useState(false);
  const stored = file?.text ?? null;
  const text = (edit ? edit.now : stored) ?? '';
  const deleted = edit?.now === null;
  const pushed = file?.kind === 'pipeline';
  const shown = pushed && !deleted ? (stored ?? '') : text;
  const markdown = path.endsWith('.md') && !deleted;

  let body;
  if (deleted)
    body = <Alert variant="warning" heading="Deleted when you save" headingLevel="none" description={pushed ? NEXT_PUSH : undefined} />;
  else if (preview && markdown) body = <Markdown text={shown} />;
  else if (pushed) body = <Source text={shown} />;
  else
    body = (
      <Textarea
        aria-label={path}
        value={text}
        onChange={(event) => onText(event.target.value)}
        spellCheck={false}
        size="sm"
        wrapperClassName="data-[size=sm]:min-h-[60vh]"
        style={MONO}
      />
    );

  return (
    <Stack gap="gap-3">
      <FileHead path={path}>
        {markdown && (
          <Button variant="neutral" appearance={preview ? 'fill' : 'outline'} size="sm" aria-pressed={preview} onClick={() => setPreview(!preview)}>
            Preview
          </Button>
        )}
        {edit && file && (
          <Button variant="neutral" appearance="outline" size="sm" onClick={onUndo}>
            Undo changes
          </Button>
        )}
        {!deleted && (
          <Button variant="critical" appearance="outline" size="sm" onClick={() => (edit?.now ? setAsking(true) : onText(null))}>
            Delete file
          </Button>
        )}
      </FileHead>
      {pushed && (
        <Alert
          heading="Uploaded via GitLab, can’t be edited here"
          headingLevel="none"
          description={`${sentBy(file.by)}; the next push updates it here.`}
        />
      )}
      {pushed && edit && !deleted && (
        <>
          <Text tag="h4" variant="bodySmMedium">
            Your unsaved text
          </Text>
          <Source text={text} />
          <Text tag="h4" variant="bodySmMedium">
            The text from GitLab
          </Text>
        </>
      )}
      {body}
      {asking && (
        <Confirm
          title={`Delete ${path}?`}
          text="What you typed in it isn’t saved and will be lost."
          action="Delete"
          onClose={() => setAsking(false)}
          onConfirm={() => {
            setAsking(false);
            onText(null);
          }}
        />
      )}
    </Stack>
  );
}
