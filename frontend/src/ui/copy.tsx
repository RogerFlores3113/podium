import { useEffect, useState } from 'react'
import { toast } from '../core/toasts'
import { IconButton } from './button'
import type { IconName } from './icon'

const SHOWN_MS = 1500

/** Puts text on the clipboard. False when the browser does not let us. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    toast('Your browser did not allow copying.', { bad: true })
    return false
  }
}

/** The same for the picture at an address. The clipboard has to be asked at once: some browsers forget the click soon. */
export async function copyPicture(address: string): Promise<boolean> {
  try {
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': asPng(address) })])
    return true
  } catch {
    toast('This picture could not be copied.', { bad: true })
    return false
  }
}

/** The only kind that every clipboard takes. */
async function asPng(address: string): Promise<Blob> {
  const picture = await createImageBitmap(await (await fetch(address)).blob())
  const canvas = new OffscreenCanvas(picture.width, picture.height)
  canvas.getContext('2d')!.drawImage(picture, 0, 0)
  return canvas.convertToBlob()
}

/** A button that shows a tick for a moment when `run` gives back true. */
export function TickButton({ icon, label, small, run, done: after = 'Done' }: {
  icon: IconName
  label: string
  /** The label while the tick is there. */
  done?: string
  small?: boolean
  run(anchor: HTMLElement): unknown
}) {
  const [done, setDone] = useState(false)
  useEffect(() => {
    if (!done) return
    const timer = setTimeout(() => setDone(false), SHOWN_MS)
    return () => clearTimeout(timer)
  }, [done])
  return <IconButton small={small} icon={done ? 'check' : icon} label={done ? after : label} onClick={async event => setDone((await run(event.currentTarget)) === true)} />
}

export function CopyButton({ text, label = 'Copy', small }: { text: () => string; label?: string; small?: boolean }) {
  return <TickButton small={small} icon="copy" label={label} done="Copied" run={() => copyText(text())} />
}
