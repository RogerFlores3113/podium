import type { MermaidConfig } from 'mermaid'

export interface Drawing {
  svg: string
  width: number
  height: number
}

/** The page's own fonts do not reach into a picture. */
const FONT = 'system-ui, sans-serif'
/** The column of a chat. Wide diagrams are laid out to fit into it, so that they can be read there. */
const WIDTH = 700
/** Colours of the page that differ from each other, and on which `accent-text` can be read. */
const SLICES = ['accent', 'code-text', 'code-name', 'code-number', 'code-key', 'muted']

/** Drawings that are kept, so that going back to a chat does not draw them again. */
const KEPT = 40
const drawings = new Map<string, Promise<Drawing>>()
let count = 0

/** Raises an Error that says where the mistake is. `theme` is the name of the colours that the page has now. */
export function draw(source: string, theme: string): Promise<Drawing> {
  const name = `${theme}\n${source}`
  const known = drawings.get(name)
  if (known) return known
  const drawing = make(source)
  drawings.set(name, drawing)
  if (drawings.size > KEPT) drawings.delete(drawings.keys().next().value!)
  // Trying again has to be possible: the reason can be that a part of Mermaid did not load.
  drawing.catch(() => drawings.delete(name))
  return drawing
}

async function make(source: string): Promise<Drawing> {
  const { default: mermaid } = await import('mermaid')
  mermaid.initialize(looks())
  return mermaid.render(`drawing-${++count}`, source, { availableWidth: WIDTH })
}

/** The colours of the page. */
function looks(): MermaidConfig {
  const page = getComputedStyle(document.documentElement)
  const colour = (name: string) => page.getPropertyValue(`--${name}`).trim()
  const text = colour('text')
  return {
    startOnLoad: false,
    securityLevel: 'strict',
    fontFamily: FONT,
    gantt: { useWidth: WIDTH, axisFormat: '%e %b' }, // with the year, the dates run into each other
    theme: 'base',
    themeVariables: {
      darkMode: page.colorScheme === 'dark',
      fontFamily: FONT,
      background: colour('surface'),
      primaryColor: colour('surface-2'),
      primaryBorderColor: colour('fill'),
      primaryTextColor: text,
      secondaryColor: colour('ok-bg'),
      secondaryTextColor: text,
      tertiaryColor: colour('warn-bg'),
      tertiaryTextColor: text,
      lineColor: colour('muted'),
      textColor: text,
      noteBkgColor: colour('mark'),
      noteTextColor: text,
      noteBorderColor: colour('line'),
      ...Object.fromEntries(Array.from({ length: 12 }, (_, index) => [`pie${index + 1}`, colour(SLICES[index % SLICES.length]!)])),
      pieSectionTextColor: colour('accent-text'),
      pieStrokeColor: colour('surface'),
      pieOuterStrokeColor: colour('surface'),
      pieOpacity: '1',
    },
  }
}

const SHARP = 2

/** As a PNG on the colour of the page. The SVG has colours that only browsers understand. */
export async function pictureOf(address: string, { width, height }: { width: number; height: number }): Promise<Blob> {
  const image = new Image(width, height)
  image.src = address
  await image.decode()
  const canvas = Object.assign(document.createElement('canvas'), { width: width * SHARP, height: height * SHARP })
  const paper = canvas.getContext('2d')!
  paper.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--surface')
  paper.fillRect(0, 0, canvas.width, canvas.height)
  paper.drawImage(image, 0, 0, canvas.width, canvas.height)
  return new Promise((resolve, reject) => canvas.toBlob(blob => (blob ? resolve(blob) : reject(new Error('The picture could not be made.')))))
}
