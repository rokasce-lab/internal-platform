import type { UIMessage } from 'ai';
import { useEffect, useState } from 'react';
import { leaveFor } from './leaveFor';

// What the server (apps/agent-chat) answers.

export type ConversationSummary = { id: string; owner: string; title: string; updatedAt: number; turns: number };
export type Conversations = { email: string; isAdmin: boolean; conversations: ConversationSummary[] };
export type Conversation = {
  messages: UIMessage[];
  /** A turn is still running on the server. */
  running: boolean;
};

export type PromptVersion = { id: number; text: string; note: string; createdBy: string; createdAt: number };
export type Prompt = {
  key: string;
  agent: string;
  agentLabel: string;
  field: 'instructions' | 'description';
  title: string;
  help: string;
  defaultText: string;
  /** What is in effect now. */
  text: string;
  version: number | 'default';
  versions: PromptVersion[];
};

type Status = 'running' | 'ok' | 'error';

export type Span = {
  id: string;
  parentId: string | null;
  kind: 'agent' | 'model' | 'tool' | 'external';
  name: string;
  status: Status;
  input: unknown;
  output: unknown;
  attrs: Record<string, unknown>;
  error: string | null;
  startedAt: number;
  endedAt: number | null;
};

export type Turn = {
  id: string;
  source: 'ui' | 'api';
  question: string;
  answer: string | null;
  status: Status;
  error: string | null;
  startedAt: number;
  endedAt: number | null;
  spans: Span[];
};

export type Trace = { owner: string; title: string; turns: Turn[] };

/** What an agent tool gives while it runs (step cards) and when it is done. */
export type AgentRun = {
  agent: string;
  label: string;
  status: 'running' | 'done';
  /** The domain agent's own message: its tool calls and text. */
  message?: UIMessage;
  text?: string;
  toolCalls: number;
  durationMs: number;
};

/** Leaves for the sign-in page, which comes back here. */
export const signIn = () => leaveFor(`/login?next=${encodeURIComponent(window.location.pathname + window.location.hash)}`);

/** fetch, except that nobody signed in means the sign-in page. */
export async function signedInFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const response = await fetch(input, init);
  if (response.status !== 401) return response;
  signIn();
  return new Promise(() => {}); // the page is going away
}

export async function read<T>(response: Response): Promise<T> {
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.detail ?? `The server answered ${response.status}.`);
  return body;
}

export const call = async <T,>(path: string, init?: RequestInit) => read<T>(await signedInFetch(path, init));

/** Loads when the path changes and whenever `again` does; what was loaded stays until the new answer is here. */
export function useLoad<T>(path: string, again?: unknown): { data?: T; error?: string } {
  const [loaded, setLoaded] = useState<{ path: string; data?: T; error?: string }>({ path });
  useEffect(() => {
    let current = true;
    call<T>(path).then(
      data => current && setLoaded({ path, data }),
      (error: Error) =>
        current && setLoaded(last => ({ path, data: last.path === path ? last.data : undefined, error: error.message })),
    );
    return () => {
      current = false;
    };
  }, [path, again]);
  return loaded.path === path ? loaded : {};
}
