const doesItself = typeof CSS !== 'undefined' && CSS.supports?.('field-sizing', 'content')

/** Makes a text field as high as its text, where the browser does not do that by itself. */
export function fit(field: HTMLTextAreaElement): void {
  if (doesItself) return
  field.style.height = 'auto'
  field.style.height = `${field.scrollHeight}px`
}
