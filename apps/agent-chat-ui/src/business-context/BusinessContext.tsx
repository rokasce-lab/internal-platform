import { Alert } from '@aurora-reactkit/components/alert';
import { Link } from '@aurora-reactkit/components/link';
import { Spinner } from '@aurora-reactkit/components/spinner';
import { Text } from '@aurora-reactkit/components/text';
import { ToastProvider } from '@aurora-reactkit/components/toast';
import { useCallback, useEffect, useRef, useState } from 'react';
import { signIn } from '../api';
import { hashOf, placeIn } from './address';
import { ApiError, SignedOut, session } from './api';
import { Confirm } from './Confirm';
import { Product } from './Product';
import { Products } from './Products';
import { SIGN_IN, SignedInAgainContext, SignedOutContext } from './useLoad';

/** The admin page of business-context-service: every product, its builds, versions and files. */
export function BusinessContext() {
  const [allowed, setAllowed] = useState(false); // false while asking the service, and while leaving to sign in
  const [problem, setProblem] = useState<Error>();
  const [place, setPlace] = useState(() => placeIn(window.location.hash));

  const [out, setOut] = useState(false); // the session ended while someone was editing
  const unsaved = useRef(false); // Product says; nothing leaves the page or the product meanwhile without asking
  const [leavingFor, setLeavingFor] = useState<string>(); // the address someone with unsaved edits wants to go to
  const here = useRef(place);
  here.current = place;

  useEffect(() => {
    const follow = () => {
      const next = placeIn(window.location.hash);
      const left = here.current;
      if (left && unsaved.current && next?.product !== left.product) {
        setLeavingFor(window.location.hash || '#/');
        window.history.replaceState(null, '', hashOf(left)); // they are still here until they agree
      } else setPlace(next);
    };
    const warn = (event: BeforeUnloadEvent) => unsaved.current && event.preventDefault();
    window.addEventListener('hashchange', follow);
    window.addEventListener('beforeunload', warn);
    return () => {
      window.removeEventListener('hashchange', follow);
      window.removeEventListener('beforeunload', warn);
    };
  }, []);
  const [signedInAgain, setSignedInAgain] = useState(0);
  const signedOut = useCallback(() => {
    if (unsaved.current) {
      setOut(true);
      return 'You’re signed out. Sign in in another tab, then try again.';
    }
    signIn();
    return null;
  }, []);
  useEffect(() => {
    if (!out) return;
    const back = () => {
      setOut(false);
      setSignedInAgain((times) => times + 1);
    };
    const again = () => session().then(back, () => {});
    window.addEventListener('focus', again); // back from signing in in another tab
    return () => window.removeEventListener('focus', again);
  }, [out]);
  useEffect(() => {
    session().then(() => setAllowed(true), (error: Error) => (error instanceof SignedOut ? signIn() : setProblem(error)));
  }, []);

  const files = place?.tab === 'files' || place?.tab === 'built'; // a tree beside a file: they take the whole width
  let page;
  if (problem instanceof ApiError && problem.status === 403)
    page = <Alert variant="warning" heading="No access" description={problem.message} />;
  else if (problem) page = <Alert variant="critical" heading="Something went wrong" description={problem.message} />;
  else if (!allowed) page = <Spinner />;
  else
    page = (
      <SignedOutContext.Provider value={signedOut}>
        {out && (
          <Alert
            variant="warning"
            heading="You’re signed out"
            headingLevel="none"
            description="Your edits are still here. Sign in in another tab, then come back."
            className="mb-6"
          >
            <Link href={SIGN_IN} target="_blank" className="shrink-0 self-center px-4">
              Sign in
            </Link>
          </Alert>
        )}
        <SignedInAgainContext.Provider value={signedInAgain}>
          {place ? <Product key={place.product} place={place} unsaved={unsaved} /> : <Products />}
        </SignedInAgainContext.Provider>
        {place && leavingFor !== undefined && (
          <Confirm
            title={`Leave ${place.product}?`}
            text="Your unsaved edits will be lost."
            action="Leave"
            keep="Stay"
            onClose={() => setLeavingFor(undefined)}
            onConfirm={() => {
              unsaved.current = false;
              setLeavingFor(undefined);
              window.location.hash = leavingFor;
            }}
          />
        )}
      </SignedOutContext.Provider>
    );
  return (
    <>
      <ToastProvider />
      <main className={`mx-auto p-6 ${files ? '' : 'max-w-6xl'}`}>
        <Text tag="h1" variant="headingSm" className="mb-6">
          Business context
        </Text>
        {page}
      </main>
    </>
  );
}
