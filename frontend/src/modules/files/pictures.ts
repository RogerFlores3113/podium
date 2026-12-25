// Phones take pictures that some providers refuse and that no model looks at in full.
const LONGEST = 2576 // pixels, the most any provider makes use of
const HEAVIEST = 3_500_000 // bytes. Anthropic takes five million, counted after packing them into text
const QUALITY = 0.9

/** The size a picture is sent in. Null when it can go as it is. */
export function sizeToSend(width: number, height: number, bytes: number): { width: number; height: number } | null {
  const scale = Math.min(1, LONGEST / Math.max(width, height))
  if (scale === 1 && bytes <= HEAVIEST) return null
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) }
}

/** The same file, or a smaller copy of a very large picture. */
export async function readyToSend(file: File): Promise<File> {
  if (!/^image\/(png|jpeg|webp|heic|heif|avif)$/.test(file.type)) return file
  const picture = await createImageBitmap(file).catch(() => null)
  if (!picture) return file // the server says what is wrong with it
  try {
    const isKnown = /png|jpeg|webp/.test(file.type)
    const size = sizeToSend(picture.width, picture.height, file.size) ?? (isKnown ? null : picture)
    if (!size) return file
    const canvas = Object.assign(document.createElement('canvas'), { width: size.width, height: size.height })
    const pen = canvas.getContext('2d')!
    pen.drawImage(picture, 0, 0, size.width, size.height)
    // Sharp letters suffer in a JPEG, so a screenshot stays a PNG as long as that is light enough.
    const exact = file.type === 'image/png' ? await encoded(canvas, 'image/png') : null
    const copy = exact && exact.size <= HEAVIEST ? exact : await asPhoto(canvas, pen)
    return copy ? new File([copy], nameFor(file.name, copy.type), { type: copy.type }) : file
  } finally {
    picture.close()
  }
}

/** A JPEG has no see-through places. Without something behind them they turn black, and black letters on them are gone. */
function asPhoto(canvas: HTMLCanvasElement, pen: CanvasRenderingContext2D): Promise<Blob | null> {
  pen.globalCompositeOperation = 'destination-over'
  pen.fillStyle = 'white'
  pen.fillRect(0, 0, canvas.width, canvas.height)
  return encoded(canvas, 'image/jpeg')
}

const encoded = (canvas: HTMLCanvasElement, type: string) => new Promise<Blob | null>(resolve => canvas.toBlob(resolve, type, QUALITY))

function nameFor(name: string, type: string): string {
  return type === 'image/jpeg' && !/\.jpe?g$/i.test(name) ? `${name.replace(/\.\w+$/, '')}.jpg` : name
}
