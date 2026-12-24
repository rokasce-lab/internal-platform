import { Alert } from '@aurora-reactkit/components/alert';
import { Badge } from '@aurora-reactkit/components/badge';
import { Button } from '@aurora-reactkit/components/button';
import { Input } from '@aurora-reactkit/components/input';
import { Textarea } from '@aurora-reactkit/components/textarea';
import { useState } from 'react';
import { call, type Prompt, useLoad } from './api';

type Change = { text: string; note: string } | { restore: number } | Record<string, never>;

/** Admin-only: edit the prompts of the orchestrator and every agent. Nothing is overwritten: each save is a new version. */
export function Prompts() {
  const [saves, setSaves] = useState(0);
  const { data, error } = useLoad<Prompt[]>('/api/prompts', saves);
  const agents = [...new Map(data?.map(p => [p.agent, p.agentLabel]))];

  return (
    <main className="debug prompts">
      <h1>Agent prompts</h1>
      <p className="muted">
        Changes apply from the next turn, in the chat and the tool API. Every save is kept as a version you can
        restore. Each turn&apos;s trace shows which versions it used.
      </p>
      {error && <p className="error">{error}</p>}
      <nav className="prompt-nav">
        {agents.map(([id, label]) => (
          <a key={id} href={`#agent-${id}`}>
            {label}
          </a>
        ))}
      </nav>
      {agents.map(([id, label]) => (
        <section key={id} id={`agent-${id}`} className="prompt-agent">
          <h2>
            {label} <code className="muted">{id}</code>
          </h2>
          {data
            ?.filter(p => p.agent === id)
            .map(p => <PromptEditor key={p.key} prompt={p} onChanged={() => setSaves(n => n + 1)} />)}
        </section>
      ))}
    </main>
  );
}

const when = (time: number) => new Date(time).toLocaleString('en-GB');

function PromptEditor({ prompt, onChanged }: { prompt: Prompt; onChanged: () => void }) {
  const { key, title, text, version, versions, defaultText } = prompt;
  const [said, setSaid] = useState<{ variant: 'success' | 'critical'; description: string }>();
  const [pending, setPending] = useState(false);
  const latest = versions[0];
  const isDefault = text === defaultText;
  const rows = Math.min(30, Math.max(prompt.field === 'description' ? 3 : 8, text.split('\n').length + 1));

  async function change(body: Change) {
    setPending(true);
    try {
      const { message } = await call<{ message: string }>(`/api/prompts/${key}`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body),
      });
      setSaid({ variant: 'success', description: message });
      onChanged();
    } catch (e) {
      setSaid({ variant: 'critical', description: (e as Error).message });
    }
    setPending(false);
  }

  return (
    <div className="prompt" id={key}>
      <div className="prompt-head">
        <h3>{title}</h3>
        <Badge size="sm" appearance="subtle" variant={isDefault ? 'neutral' : 'warning'}>
          {version === 'default' ? 'default (never edited)' : `version ${version}`}
          {version !== 'default' && (isDefault ? ' · same as default' : ' · edited')}
        </Badge>
        {latest && (
          <span className="muted">
            last saved by {latest.createdBy}, {when(latest.createdAt)}
          </span>
        )}
      </div>
      <p className="muted">{prompt.help}</p>
      {said && <Alert {...said} />}
      {/* key: a new version remounts the form, so the textarea shows the saved text. */}
      <form
        key={version}
        className="prompt-form"
        onSubmit={e => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          void change({ text: String(form.get('text')), note: String(form.get('note')) });
        }}
      >
        <Textarea
          name="text"
          aria-label={title}
          defaultValue={text}
          rows={rows}
          spellCheck={false}
          inputClassName="prompt-text"
        />
        <div className="prompt-actions">
          <Input
            name="note"
            size="sm"
            aria-label="Change note"
            placeholder="What changed and why (optional)"
            maxLength={300}
          />
          <Button type="submit" variant="accent" size="sm" loading={pending}>
            Save new version
          </Button>
        </div>
      </form>
      <div className="prompt-footer">
        {!isDefault && (
          <div>
            <Button variant="accent" appearance="transparent" size="sm" disabled={pending} onClick={() => change({})}>
              Reset to default
            </Button>
          </div>
        )}
        <details>
          <summary>Default text</summary>
          <pre>{defaultText}</pre>
        </details>
        {versions.length > 0 && (
          <details>
            <summary>History ({versions.length})</summary>
            <ol className="prompt-history">
              {versions.map((v, i) => (
                <li key={v.id}>
                  <details>
                    <summary>
                      <strong>Version {v.id}</strong>
                      {i === 0 && ' (current)'} · {v.createdBy} · {when(v.createdAt)}
                      {v.note && <> · {v.note}</>}
                    </summary>
                    <pre>{v.text}</pre>
                    {i > 0 && (
                      <Button
                        variant="accent"
                        appearance="transparent"
                        size="sm"
                        disabled={pending}
                        onClick={() => change({ restore: v.id })}
                      >
                        Restore this version
                      </Button>
                    )}
                  </details>
                </li>
              ))}
            </ol>
          </details>
        )}
      </div>
    </div>
  );
}
