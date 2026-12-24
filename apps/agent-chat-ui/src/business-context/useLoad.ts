import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { SignedOut } from './api';

/** The sign-in page, for a link that opens in a new tab: it comes back to this page there. */
export const SIGN_IN = '/login?next=%2Fbusiness-context%2F';

/** What a screen calls on a 401, nobody is signed in: the App leaves for the sign-in, or, while there are unsaved edits,
 * stays, says so on the page, and returns what to say in a dialog. */
export const SignedOutContext = createContext<() => string | null>(() => null);
/** How many times someone signed in again without leaving the page: every load runs again then. */
export const SignedInAgainContext = createContext(0);

/** `put`: shows data known to be right without asking for it, such as what was just saved. */
export type Loaded<T> = { data?: T; error?: Error; loading: boolean; reload: () => void; put: (data: T) => void };

/** Runs `load` when `keys` change and on `reload()`. A SignedOut ends the session; any other failure is `error`, next to
 * the last `data` there was. `last` is data to show until the first load is done. */
export function useLoad<T>(load: () => Promise<T>, keys: unknown[], last?: T): Loaded<T> {
  const signedOut = useContext(SignedOutContext);
  const signedInAgain = useContext(SignedInAgainContext);
  const [state, setState] = useState<{ data?: T; error?: Error; loading: boolean }>({ data: last, loading: true });
  const [round, setRound] = useState(0);
  useEffect(() => {
    let current = true;
    setState((before) => ({ ...before, loading: true }));
    load().then(
      (data) => current && setState({ data, loading: false }),
      (error: Error) => {
        if (!current) return;
        const over = error instanceof SignedOut;
        setState((before) => ({ data: before.data, error: over ? undefined : error, loading: false }));
        if (over) signedOut();
      },
    );
    return () => {
      current = false;
    };
    // `load` is a new function each render; `keys` say when it means something else.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...keys, round, signedInAgain]);
  const reload = useCallback(() => setRound((n) => n + 1), []);
  const put = useCallback((data: T) => setState((before) => ({ ...before, data })), []);
  return { ...state, reload, put };
}

/** A change's failure: a message to show, or null when the page is leaving for the sign-in. */
export function failure(error: unknown, signedOut: () => string | null): string | null {
  if (error instanceof SignedOut) return signedOut();
  return error instanceof Error ? error.message : String(error);
}
