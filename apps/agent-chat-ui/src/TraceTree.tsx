import { Badge } from '@aurora-reactkit/components/badge';
import type { Span, Turn } from './api';

// One turn as a span tree with a waterfall bar per span (G21).

type Node = Span & { children: Node[] };

function buildTree(spans: Span[]): Node[] {
  const nodes = new Map<string, Node>(spans.map(s => [s.id, { ...s, children: [] }]));
  const roots: Node[] = [];
  for (const node of nodes.values()) {
    const parent = node.parentId ? nodes.get(node.parentId) : undefined;
    if (parent) parent.children.push(node);
    else roots.push(node);
  }
  return roots;
}

function ms(n: number) {
  return n >= 1000 ? `${(n / 1000).toFixed(2)} s` : `${n} ms`;
}

function sum(spans: Span[], key: string) {
  return spans.reduce((total, s) => total + (typeof s.attrs[key] === 'number' ? (s.attrs[key] as number) : 0), 0);
}

export function TraceTree({ turn }: { turn: Turn }) {
  const { spans } = turn;
  const start = turn.startedAt;
  const end = turn.endedAt ?? Math.max(Date.now(), ...spans.map(s => s.endedAt ?? 0));
  const total = Math.max(end - start, 1);
  const models = spans.filter(s => s.kind === 'model');
  const mcpCalls = spans.filter(s => s.kind === 'tool' && s.parentId && spans.find(p => p.id === s.parentId)?.name !== 'orchestrator');

  return (
    <section className="turn" id={`turn-${turn.id}`}>
      <h2>
        <Badge
          size="sm"
          variant={turn.status === 'ok' ? 'success' : turn.status === 'error' ? 'critical' : 'warning'}
        >
          {turn.status}
        </Badge>{' '}
        {turn.question}
      </h2>
      <p className="muted">
        {new Date(turn.startedAt).toLocaleString()} · {turn.source} · {ms(end - start)} · {models.length} model calls ·{' '}
        {sum(models, 'inputTokens')} in / {sum(models, 'outputTokens')} out tokens · {mcpCalls.length} agent tool calls
      </p>
      {turn.error && <p className="error">{turn.error}</p>}
      <div className="spans">
        {buildTree(spans).map(node => (
          <SpanRow key={node.id} node={node} start={start} total={total} depth={0} />
        ))}
      </div>
      {turn.answer && (
        <details>
          <summary>Final answer</summary>
          <div className="text">{turn.answer}</div>
        </details>
      )}
    </section>
  );
}

function SpanRow({ node, start, total, depth }: { node: Node; start: number; total: number; depth: number }) {
  const end = node.endedAt ?? Date.now();
  const left = ((node.startedAt - start) / total) * 100;
  const width = Math.max(((end - node.startedAt) / total) * 100, 0.5);
  const a = node.attrs;
  const facts = [
    ms(end - node.startedAt),
    typeof a.inputTokens === 'number' ? `${a.inputTokens} in / ${a.outputTokens ?? 0} out` : null,
    typeof a.finishReason === 'string' ? a.finishReason : null,
    node.status === 'running' ? 'running' : null,
  ]
    .filter(Boolean)
    .join(' · ');

  return (
    <div className="span-node">
      <details className={`span ${node.kind} ${node.status}`}>
        <summary>
          <span className="span-label" style={{ paddingLeft: depth * 16 }}>
            <span className="kind">{node.kind}</span> {node.name}
          </span>
          <span className="span-facts">{facts}</span>
          <span className="bar-track">
            <span className="bar" style={{ left: `${left}%`, width: `${width}%` }} />
          </span>
        </summary>
        <div className="span-body" style={{ marginLeft: depth * 16 }}>
          {node.error && <p className="error">{node.error}</p>}
          <Payload label="Input" value={node.input} />
          <Payload label="Output" value={node.output} />
          <Payload label="Attributes" value={node.attrs} />
        </div>
      </details>
      {node.children.map(child => (
        <SpanRow key={child.id} node={child} start={start} total={total} depth={depth + 1} />
      ))}
    </div>
  );
}

function Payload({ label, value }: { label: string; value: unknown }) {
  if (value === null || value === undefined) return null;
  return (
    <details>
      <summary>{label}</summary>
      <pre>{typeof value === 'string' ? value : JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}
