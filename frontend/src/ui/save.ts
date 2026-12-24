const KEEP_MS = 60_000

/** Puts what is at an address among the person's downloads. */
export function save(name: string, address: string): void {
  Object.assign(document.createElement('a'), { href: address, download: name }).click()
}

export const saveText = (name: string, text: string): void => saveBlob(name, new Blob([text], { type: 'text/plain' }))

export function saveBlob(name: string, content: Blob): void {
  const address = URL.createObjectURL(content)
  save(name, address)
  setTimeout(() => URL.revokeObjectURL(address), KEEP_MS) // the browser may read it only after a question
}
