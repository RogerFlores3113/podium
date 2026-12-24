/** Letters in the same order, with anything between them: "snt5" finds "Sonnet 5". Lower is better, null is no match. */
export function distance(text: string, wanted: string): number | null {
  const all = text.toLowerCase()
  let at = -1
  let gaps = 0
  for (const letter of wanted.toLowerCase().replace(/\s+/g, '')) {
    const next = all.indexOf(letter, at + 1)
    if (next < 0) return null
    if (at >= 0) gaps += next - at - 1
    else gaps += next / 4 // a match further back is worth a little less
    at = next
  }
  return gaps
}
