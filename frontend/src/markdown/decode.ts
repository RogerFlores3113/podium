const ENTITIES = new Map([['amp', '&'], ['lt', '<'], ['gt', '>'], ['quot', '"'], ['apos', "'"], ['nbsp', '\u00a0']])
let decoder: HTMLTextAreaElement | undefined

/** `&copy;` and the like. A text area turns them into letters without ever running anything. */
export function decode(text: string): string {
  if (!text.includes('&')) return text
  return text.replace(/&(#x?[0-9a-f]+|[a-z][a-z0-9]*);/gi, (all, name: string) => {
    const usual = ENTITIES.get(name)
    if (usual) return usual
    decoder ??= document.createElement('textarea')
    decoder.innerHTML = all
    return decoder.value
  })
}
