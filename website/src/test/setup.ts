import '@testing-library/jest-dom/vitest';
import { afterEach } from 'vitest';
import { cleanup } from '@testing-library/react';

// Node 26 may leave the jsdom storage globals unavailable even with a jsdom URL.
class MemoryStorage implements Storage {
  private values = new Map<string, string>();
  get length() { return this.values.size; }
  clear() { this.values.clear(); }
  getItem(key: string) { return this.values.get(String(key)) ?? null; }
  key(index: number) { return [...this.values.keys()][index] ?? null; }
  removeItem(key: string) { this.values.delete(String(key)); }
  setItem(key: string, value: string) { this.values.set(String(key), String(value)); }
}
const localStore = new MemoryStorage();
const sessionStore = new MemoryStorage();
Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: localStore });
Object.defineProperty(window, 'localStorage', { configurable: true, value: localStore });
Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: sessionStore });
Object.defineProperty(window, 'sessionStorage', { configurable: true, value: sessionStore });

afterEach(() => {
  cleanup();
  localStore.clear();
  sessionStore.clear();
});

// jsdom non implementa queste API usate da animazioni e canvas.
class IO {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords() { return []; }
}
(globalThis as unknown as { IntersectionObserver: unknown }).IntersectionObserver ??= IO;
window.matchMedia ??= ((q: string) => ({ matches: false, media: q, onchange: null, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false })) as unknown as typeof window.matchMedia;
window.scrollTo = (() => {}) as typeof window.scrollTo;
HTMLCanvasElement.prototype.getContext = (() => null) as unknown as typeof HTMLCanvasElement.prototype.getContext;
