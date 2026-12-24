import { Button } from '@aurora-reactkit/components/button';
import { useState } from 'react';
import { call, type Conversations, useLoad } from './api';
import { leaveFor } from './leaveFor';

const PAGES = [
  { section: 'c', href: '/', label: 'Chat' },
  { section: 'business-context', href: '/business-context/', label: 'Business context' },
  { section: 'debug', href: '/debug', label: 'Debug panel' },
  { section: 'admin', href: '/admin/prompts', label: 'Agent prompts', adminOnly: true },
];

/** The platform's menu, on every page; in the chat also its conversations. */
export function Sidebar({ section, activeId, again }: { section: string; activeId: string; again: number }) {
  const { data, error } = useLoad<Conversations>('/api/conversations', again);
  const [failure, setFailure] = useState('');
  const signOut = () =>
    call('/api/logout', { method: 'POST' }).then(
      () => leaveFor('/login'),
      (e: Error) => setFailure(e.message),
    );
  const link = (href: string, label: string, active: boolean) => (
    <a key={href} href={href} className={active ? 'active' : ''} aria-current={active ? 'page' : undefined} title={label}>
      {label}
    </a>
  );
  return (
    <aside className="sidebar">
      <nav className="pages" aria-label="Pages">
        {PAGES.filter(p => !p.adminOnly || data?.isAdmin).map(p => link(p.href, p.label, p.section === section))}
      </nav>
      {section === 'c' && (
        <nav className="conversations" aria-label="Conversations">
          <Button asChild variant="accent" size="sm">
            <a href="/">+ New chat</a>
          </Button>
          {data?.conversations.map(c => link(`/c/${c.id}`, c.title || 'Untitled', c.id === activeId))}
        </nav>
      )}
      <div className="sidebar-footer">
        {(error || failure) && <span className="error">{error || failure}</span>}
        <span className="muted">{data?.email}</span>
        <Button type="button" variant="neutral" appearance="transparent" size="sm" onClick={signOut}>
          Sign out
        </Button>
      </div>
    </aside>
  );
}
