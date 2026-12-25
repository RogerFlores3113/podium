/** Lets the person choose files in the system's own window. Empty when they changed their mind. */
export function pickFiles(more: { accept?: string; multiple?: boolean } = {}): Promise<File[]> {
  const input = Object.assign(document.createElement('input'), { type: 'file', hidden: true, ...more })
  document.body.append(input) // Safari forgets inputs that are not on the page
  return new Promise<File[]>(resolve => {
    input.addEventListener('change', () => resolve([...input.files!]))
    input.addEventListener('cancel', () => resolve([]))
    input.click()
  }).finally(() => input.remove())
}
