import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';
import { _setLangForTests } from '../i18n';

// I test dell'interfaccia sono scritti in italiano (lingua dei testi nel codice), qualunque sia la lingua del sistema.
_setLangForTests('it');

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
  try { sessionStorage.clear(); localStorage.removeItem('nexus.scope'); } catch { /* jsdom senza storage */ }
  vi.restoreAllMocks();
});

// jsdom non implementa ResizeObserver (usato dai grafici Recharts).
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver ??= ResizeObserverStub;
