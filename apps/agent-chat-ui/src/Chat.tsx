import { useChat } from '@ai-sdk/react';
import { Button } from '@aurora-reactkit/components/button';
import { Textarea } from '@aurora-reactkit/components/textarea';
import { DefaultChatTransport, type UIMessage } from 'ai';
import { useRef, useState } from 'react';
import { type AgentRun, read, signedInFetch } from './api';
import { leaveFor } from './leaveFor';
import { Markdown } from './Markdown';

type Metadata = { turnId?: string };

/** Reconnects per turn before giving up: the proxy cuts each request at ~15 s, so ~15 minutes. */
const MAX_RECONNECTS = 60;

export function Chat({
  id,
  initialMessages,
  running,
  onFinish,
}: {
  id: string;
  initialMessages: UIMessage[];
  /** A turn is still running on the server (page reloaded mid-turn): reconnect to it. */
  running: boolean;
  onFinish: () => void;
}) {
  const [input, setInput] = useState('');
  const [reconnecting, setReconnecting] = useState(false);
  const reconnects = useRef(0);
  const answered = useRef(false);

  async function ask(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
    const response = await signedInFetch(input, init);
    if (!response.ok) await read(response); // throws what the server says
    if (response.status !== 204) return response;
    // The turn is no longer in the server's memory (it restarted): what is stored is all there is.
    leaveFor(`/c/${id}`);
    return new Promise(() => {}); // the page is going away
  }

  function reconnect(after: number) {
    if (reconnects.current >= MAX_RECONNECTS) {
      setReconnecting(false);
      return;
    }
    reconnects.current += 1;
    setReconnecting(true);
    setTimeout(async () => {
      answered.current = false;
      await resumeStream();
      // useChat calls onFinish only when there was a stream; without one the server wasn't there.
      if (!answered.current) reconnect(1000);
    }, after);
  }

  const { messages, sendMessage, status, stop, error, resumeStream } = useChat({
    id,
    messages: initialMessages,
    resume: running,
    transport: new DefaultChatTransport({
      api: '/api/chat',
      fetch: ask,
      // Only the newest message is sent; the server keeps the history.
      prepareSendMessagesRequest: ({ messages, id }) => ({ body: { id, message: messages.at(-1) } }),
    }),
    onFinish: ({ isDisconnect }) => {
      answered.current = true;
      // The turn runs on the server; a cut connection only means we reconnect and get a replay.
      if (isDisconnect && reconnects.current < MAX_RECONNECTS) {
        reconnect(300);
        return;
      }
      reconnects.current = 0;
      setReconnecting(false);
      onFinish();
    },
  });
  const busy = status === 'submitted' || status === 'streaming' || reconnecting;

  return (
    <main className="chat">
      <div className="messages">
        {messages.length === 0 && (
          <div className="empty">
            <h2>Ask about finance, company data or apps data</h2>
            <p className="muted">
              The orchestrator routes your question to domain agents, which query data through the MCP gateway.
            </p>
          </div>
        )}
        {messages.map(m => (
          <Message key={m.id} message={m} conversationId={id} />
        ))}
        {status === 'submitted' && !reconnecting && <p className="muted">Thinking…</p>}
        {reconnecting && status !== 'streaming' && <p className="muted">Reconnecting…</p>}
        {error && !reconnecting && <p className="error">Error: {error.message}</p>}
      </div>
      <form
        className="composer"
        onSubmit={e => {
          e.preventDefault();
          if (!input.trim() || busy) return;
          reconnects.current = 0;
          sendMessage({ text: input });
          setInput('');
        }}
      >
        <Textarea
          wrapperClassName="composer-input"
          aria-label="Your question"
          value={input}
          onChange={e => setInput(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }}
          placeholder="Ask a question…"
          rows={2}
        />
        {busy ? (
          <Button
            type="button"
            variant="critical"
            appearance="outline"
            onClick={() => {
              // Closing the connection doesn't stop the turn on the server; this does.
              void signedInFetch(`/api/chat/${encodeURIComponent(id)}/stop`, { method: 'POST' });
              reconnects.current = MAX_RECONNECTS;
              setReconnecting(false);
              stop();
            }}
          >
            Stop
          </Button>
        ) : (
          <Button type="submit" variant="accent" disabled={!input.trim()}>
            Send
          </Button>
        )}
      </form>
    </main>
  );
}

function Message({ message, conversationId }: { message: UIMessage; conversationId: string }) {
  const turnId = (message.metadata as Metadata | undefined)?.turnId;
  return (
    <div className={`message ${message.role}`}>
      {message.parts.map((part, i) => {
        if (part.type === 'text') {
          // User text stays as typed; agent answers are Markdown.
          if (message.role === 'user') return <div key={i} className="text">{part.text}</div>;
          return <Markdown key={i} text={part.text} />;
        }
        if (part.type.startsWith('tool-')) return <AgentCard key={i} part={part as unknown as ToolPart} />;
        return null;
      })}
      {message.role === 'assistant' && turnId && (
        <a className="trace-link" href={`/debug/${conversationId}#turn-${turnId}`}>
          View trace
        </a>
      )}
    </div>
  );
}

type ToolPart = {
  type: string;
  state: 'input-streaming' | 'input-available' | 'output-available' | 'output-error' | string;
  input?: { task?: string };
  output?: AgentRun;
  errorText?: string;
  preliminary?: boolean;
};

/** Inline step card for one orchestrator → agent call (G21). */
function AgentCard({ part }: { part: ToolPart }) {
  const agent = part.type.slice('tool-'.length);
  const run = part.output;
  const running = part.state !== 'output-available' && part.state !== 'output-error';
  const state =
    part.state === 'output-error' ? 'failed' : running || run?.status === 'running' ? 'running' : 'done';
  const summary = [
    `→ ${run?.label ?? agent}`,
    state,
    run ? `${run.toolCalls} tool call${run.toolCalls === 1 ? '' : 's'}` : null,
    run ? `${(run.durationMs / 1000).toFixed(1)} s` : null,
  ]
    .filter(Boolean)
    .join(' · ');

  return (
    <details className={`card ${state}`}>
      <summary>{summary}</summary>
      {part.input?.task && (
        <p>
          <strong>Task:</strong> {part.input.task}
        </p>
      )}
      {part.errorText && <p className="error">{part.errorText}</p>}
      {run?.message?.parts.map((p, i) => {
        if (p.type === 'text') {
          return (
            <div key={i} className="sub">
              <Markdown text={p.text} />
            </div>
          );
        }
        if (p.type === 'dynamic-tool') {
          return (
            <details key={i} className="subtool">
              <summary>
                {p.toolName} · {p.state}
              </summary>
              <pre>{JSON.stringify(p.input, null, 2)}</pre>
              {'output' in p && p.output !== undefined && <pre>{JSON.stringify(p.output, null, 2)}</pre>}
              {'errorText' in p && p.errorText && <p className="error">{p.errorText}</p>}
            </details>
          );
        }
        return null;
      })}
      {!run?.message && run?.text && (
        <div className="sub">
          <Markdown text={run.text} />
        </div>
      )}
    </details>
  );
}
