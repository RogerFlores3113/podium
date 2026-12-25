const PLACE = /\{\{\s*([^{}]+?)\s*\}\}/g

/** The names between double braces, each once: "About {{topic}}" has "topic". */
export function placesIn(text: string): string[] {
  return [...new Set([...text.matchAll(PLACE)].map(found => found[1]!))]
}

/** Without a value, the place stays as it is. */
export function filled(text: string, values: Readonly<Record<string, string>>): string {
  return text.replace(PLACE, (place, name: string) => values[name] || place)
}
