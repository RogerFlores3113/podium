import { cleanup, configure } from '@testing-library/react'
import { afterEach, beforeEach } from 'vitest'

if (typeof document !== 'undefined') {
  // What jsdom leaves out. Real browsers are tested in e2e/.
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.PointerEvent ??= class extends MouseEvent {} as typeof PointerEvent
  globalThis.DragEvent ??= class extends MouseEvent {} as typeof DragEvent
  globalThis.matchMedia ??= (media: string) => Object.assign(new EventTarget(), { media, matches: false }) as MediaQueryList
  HTMLElement.prototype.showPopover ??= function (this: HTMLElement) {
    this.style.display = 'block'
  }
  HTMLElement.prototype.hidePopover ??= function (this: HTMLElement) {
    this.style.display = 'none'
  }
  const focused = new WeakMap<HTMLDialogElement, Element | null>()
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    focused.set(this, document.activeElement)
    this.open = true
    this.querySelector<HTMLElement>('input, textarea, select, button, a[href]')?.focus()
  }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false
    const before = focused.get(this)
    if (before instanceof HTMLElement) before.focus()
  }

  configure({ asyncUtilTimeout: 5000 }) // a busy computer needs longer to load a page for the first time
  beforeEach(() => {
    localStorage.clear()
    history.replaceState(null, '', '/')
  })
  afterEach(cleanup)
}
