import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, beforeEach, expect, vi } from 'vitest';

// React's warnings (bad nesting, missing keys) fail the test that caused them: React swallows a throw from inside
// console.error, so this checks afterwards.
let errors: unknown[][] = [];
const log = console.error;
beforeEach(() => {
  errors = [];
  console.error = (...args: unknown[]) => {
    errors.push(args);
    log(...args);
  };
});

afterEach(() => {
  console.error = log;
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, '', '/');
  expect(errors.map((args) => String(args[0]))).toEqual([]);
});

Element.prototype.scrollIntoView ??= () => {}; // jsdom has no layout
// jsdom has neither; Radix and sonner ask for them.
window.matchMedia ??= (query: string) =>
  ({
    matches: false,
    media: query,
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent: () => false,
  }) as MediaQueryList;
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
