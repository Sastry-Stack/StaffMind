import "@testing-library/jest-dom";

class MemoryStorage implements Storage {
  #m = new Map<string, string>();
  get length() { return this.#m.size; }
  key(i: number) { return Array.from(this.#m.keys())[i] ?? null; }
  getItem(k: string) { return this.#m.has(k) ? this.#m.get(k)! : null; }
  setItem(k: string, v: string) { this.#m.set(String(k), String(v)); }
  removeItem(k: string) { this.#m.delete(k); }
  clear() { this.#m.clear(); }
}

for (const name of ["localStorage", "sessionStorage"] as const) {
  const existing = (window as unknown as Record<string, unknown>)[name] as Storage | undefined;
  if (typeof existing?.clear !== "function") {
    Object.defineProperty(window, name, {
      configurable: true, writable: true, value: new MemoryStorage(),
    });
  }
}

Object.defineProperty(window, "matchMedia", {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => {},
  }),
});
