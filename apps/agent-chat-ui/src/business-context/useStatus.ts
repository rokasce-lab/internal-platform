import { useEffect } from 'react';
import { ApiError, type Status, status } from './api';
import { type Loaded, useLoad } from './useLoad';

/** How often a running build is asked about. */
export const POLL_MS = 3000;

/** A product's build state, asked again while it builds. A hiccup of the server meanwhile doesn't show. */
export function useStatus(name: string): Loaded<Status> {
  const loaded = useLoad(() => status(name), [name]);
  const { data, error, loading, reload } = loaded;
  const refused = error instanceof ApiError && error.status < 500;
  const building = data?.state === 'building' && !refused;
  useEffect(() => {
    if (!building || loading) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [building, loading, reload]);
  return building ? { ...loaded, error: undefined } : loaded;
}
