import { Alert } from '@aurora-reactkit/components/alert';
import { Button } from '@aurora-reactkit/components/button';

/** Why the server sent the browser back here (`SignInError` in apps/agent-chat's oidc.py). */
const PROBLEMS: Record<string, string> = {
  failed: 'Signing in didn’t work. Please try again.',
  refused: 'This account can’t sign in here.',
  unavailable: 'The sign-in service can’t be reached. Please try again in a few minutes.',
};

export function Login() {
  const params = new URLSearchParams(window.location.search);
  const error = params.get('error');
  // The server decides which return addresses are fine, and sends the browser on to the sign-in provider.
  const signIn = `/api/login?next=${encodeURIComponent(params.get('next') ?? '/')}`;
  return (
    <main className="login">
      <h1>Internal platform</h1>
      <p className="muted">PoC. Internal product team only; no personal data.</p>
      <div className="login-form">
        {error && <Alert variant="critical" description={PROBLEMS[error] ?? PROBLEMS.failed} />}
        <Button asChild variant="accent">
          <a href={signIn}>Sign in</a>
        </Button>
      </div>
    </main>
  );
}
