/** jsdom lacks a few browser APIs the charts and map rely on. */
import { afterEach, vi } from 'vitest'
import { cleanup } from '@testing-library/react'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

// The barograph observes its container to size the SVG.
if (!globalThis.ResizeObserver) {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver
}

// The theme helpers read prefers-color-scheme.
if (!window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia
}

// jsdom has no layout, so SVG geometry calls need stubbing.
if (!SVGElement.prototype.getBoundingClientRect) {
  SVGElement.prototype.getBoundingClientRect = () =>
    ({ x: 0, y: 0, width: 900, height: 300, top: 0, left: 0, right: 900, bottom: 300, toJSON: () => {} }) as DOMRect
}
