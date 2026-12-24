import { Alert } from '@aurora-reactkit/components/alert';
import { Button } from '@aurora-reactkit/components/button';
import { FormControl, FormField, FormLabel } from '@aurora-reactkit/components/form-field';
import { Input } from '@aurora-reactkit/components/input';
import { type FormEvent, useState } from 'react';
import { read } from './api';
import { leaveFor } from './leaveFor';

export function Login() {
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);

  async function signIn(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setPending(true);
    try {
      const response = await fetch('/api/login', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          email: form.get('email'),
          password: form.get('password'),
          next: new URLSearchParams(window.location.search).get('next'),
        }),
      });
      // The server says where to go: only it decides which addresses are fine.
      leaveFor((await read<{ next: string }>(response)).next);
    } catch (failure) {
      setError((failure as Error).message);
      setPending(false);
    }
  }

  return (
    <main className="login">
      <h1>Internal platform</h1>
      <p className="muted">PoC. Internal product team only; no personal data.</p>
      <form onSubmit={signIn} className="login-form">
        <FormField required>
          <FormLabel>Email</FormLabel>
          <FormControl>
            <Input name="email" type="email" autoComplete="username" required />
          </FormControl>
        </FormField>
        <FormField required>
          <FormLabel>Password</FormLabel>
          <FormControl>
            <Input name="password" type="password" autoComplete="current-password" required />
          </FormControl>
        </FormField>
        {error && <Alert variant="critical" description={error} />}
        <Button type="submit" variant="accent" loading={pending}>
          Sign in
        </Button>
      </form>
    </main>
  );
}
