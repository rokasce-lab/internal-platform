import { Button } from '@aurora-reactkit/components/button';
import { useEffect, useState } from 'react';
import { call, type Conversations, type Trace, useLoad } from './api';
import { leaveFor } from './leaveFor';
import { TraceTree } from './TraceTree';

/** Conversation list for debugging: your own, or everyone's for admins (G22). */
export function DebugIndex() {
  const { data, error } = useLoad<Conversations>('/api/conversations?everyone=true');
  return (
    <main className="debug">
      <h1>Debug panel</h1>
      {error && <p className="error">{error}</p>}
      {data && (
        <>
          <p className="muted">{data.isAdmin ? 'All conversations, including tool API calls.' : 'Your conversations.'}</p>
          <table>
            <thead>
              <tr>
                <th>Conversation</th>
                {data.isAdmin && <th>Owner</th>}
                <th>Turns</th>
                <th>Last activity</th>
              </tr>
            </thead>
            <tbody>
              {data.conversations.map(c => (
                <tr key={c.id}>
                  <td>
                    <a href={`/debug/${c.id}`}>{c.title || c.id}</a>
                  </td>
                  {data.isAdmin && <td>{c.owner}</td>}
                  <td>{c.turns}</td>
                  <td>{new Date(c.updatedAt).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </main>
  );
}

export function DebugConversation({ id }: { id: string }) {
  const { data, error } = useLoad<Trace>(`/api/conversations/${id}/trace`);
  const [failure, setFailure] = useState('');
  // The address may name a turn (#turn-…), which is only here once the trace is.
  useEffect(() => {
    if (data) document.getElementById(window.location.hash.slice(1))?.scrollIntoView();
  }, [data]);

  async function remove() {
    try {
      await call(`/api/conversations/${id}`, { method: 'DELETE' });
      leaveFor('/debug');
    } catch (e) {
      setFailure((e as Error).message);
    }
  }

  return (
    <main className="debug">
      <p>
        <a href="/debug">← All conversations</a>
        {data && !data.owner.startsWith('api:') && (
          <>
            {' · '}
            <a href={`/c/${id}`}>Open chat</a>
          </>
        )}
      </p>
      {(error || failure) && <p className="error">{error || failure}</p>}
      {data && (
        <>
          <h1>{data.title || id}</h1>
          <p className="muted">
            {data.owner} · {data.turns.length} turn{data.turns.length === 1 ? '' : 's'} · {id}
          </p>
          <Button type="button" variant="critical" size="sm" onClick={remove}>
            Delete conversation and traces
          </Button>
          {data.turns.map(turn => (
            <TraceTree key={turn.id} turn={turn} />
          ))}
        </>
      )}
    </main>
  );
}
