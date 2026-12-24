import { useEffect, useState } from 'react';
import { type Conversation, useLoad } from './api';
import { BusinessContext } from './business-context/BusinessContext';
import { Chat } from './Chat';
import { DebugConversation, DebugIndex } from './Debug';
import { Login } from './Login';
import { Prompts } from './Prompts';
import { Sidebar } from './Sidebar';

const SECTIONS = ['login', 'business-context', 'debug', 'admin'];

/** Which page the address names; anything unknown is a new chat. */
function pageInAddress() {
  const [, section, id] = window.location.pathname.split('/');
  if (SECTIONS.includes(section) || (section === 'c' && id)) return { section, id };
  return { section: 'c', id: crypto.randomUUID() };
}

/** Every page of the platform, beside one sidebar. */
export function App() {
  const [{ section, id }] = useState(pageInAddress);
  const [answers, setAnswers] = useState(0);
  useEffect(() => {
    if (section === 'c' && window.location.pathname !== `/c/${id}`) window.history.replaceState(null, '', `/c/${id}`);
  }, [section, id]);

  if (section === 'login') return <Login />;
  return (
    <div className="shell">
      {/* Read again after an answer, so that a new conversation shows up. */}
      <Sidebar section={section} activeId={id} again={answers} />
      {section === 'c' ? (
        <ChatPage id={id} onFinish={() => setAnswers(n => n + 1)} />
      ) : (
        <div className="page">
          {section === 'business-context' && <BusinessContext />}
          {section === 'debug' && (id ? <DebugConversation id={id} /> : <DebugIndex />)}
          {section === 'admin' && <Prompts />}
        </div>
      )}
    </div>
  );
}

function ChatPage({ id, onFinish }: { id: string; onFinish: () => void }) {
  const { data, error } = useLoad<Conversation>(`/api/conversations/${id}`);
  if (error) return <main className="debug error">{error}</main>;
  if (!data) return null;
  return <Chat id={id} initialMessages={data.messages} running={data.running} onFinish={onFinish} />;
}
