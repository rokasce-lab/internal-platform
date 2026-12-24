import { memo } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ChartBlock, parseChart } from './ChartBlock';

// Agent answers as Markdown (GitHub flavour: tables, lists, code). Raw HTML is
// not rendered. A ```chart block becomes a graph once its JSON is complete and
// valid; until then (still streaming, or a bad spec) its source shows collapsed.

export const Markdown = memo(function Markdown({ text }: { text: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noreferrer" />,
          pre: ({ node: _node, children, ...props }) => {
            // Chart blocks render their own figure, not inside <pre>.
            const child = Array.isArray(children) ? children[0] : children;
            const className = (child as { props?: { className?: string } } | undefined)?.props?.className ?? '';
            if (className.includes('language-chart')) return <>{children}</>;
            return <pre {...props}>{children}</pre>;
          },
          code: ({ node: _node, className, children, ...props }) => {
            if (className?.includes('language-chart')) {
              const source = String(children);
              const spec = parseChart(source);
              if (spec) return <ChartBlock spec={spec} />;
              return (
                <details className="chart-pending">
                  <summary>Chart (not drawn yet: incomplete or invalid spec)</summary>
                  <pre>
                    <code>{source}</code>
                  </pre>
                </details>
              );
            }
            return (
              <code className={className} {...props}>
                {children}
              </code>
            );
          },
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
});
