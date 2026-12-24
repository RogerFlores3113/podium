import { cleanup } from '@testing-library/react'
import { afterEach, beforeEach } from 'vitest'

if (typeof document !== 'undefined') {
  // What jsdom leaves out. Real browsers are tested in e2e/.
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.PointerEvent ??= class extends MouseEvent {} as typeof PointerEvent
  HTMLElement.prototype.showPopover ??= function (this: HTMLElement) {
    this.style.display = 'block'
  }
  HTMLElement.prototype.hidePopover ??= function (this: HTMLElement) {
    this.style.display = 'none'
  }
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true
  }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false
  }

  beforeEach(() => {
    localStorage.clear()
    history.replaceState(null, '', '/')
  })
  afterEach(cleanup)
}
