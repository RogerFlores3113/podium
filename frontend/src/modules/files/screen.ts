// A picture of a window or of the whole screen. Which one, the browser asks every time.
import type { Composer } from '../../core/module'
import { toast } from '../../core/toasts'
import { attach } from './attach'

const SETTLE_MS = 300 // until the window in which the browser asked is gone from the screen
const PATIENCE_MS = 5000 // for a first picture

/** Newer than the types that TypeScript has, and not in every browser. */
declare const CaptureController: undefined | (new () => { setFocusBehavior(behaviour: 'no-focus-change'): void })

/** Phones cannot, nor can pages without https. */
export const canSeeScreen = () => Boolean(navigator.mediaDevices?.getDisplayMedia)

/** Puts it into the message. */
export async function takeScreenshot(composer: Composer): Promise<void> {
  try {
    const seen = await look()
    if (seen) attach([new File([seen], `Screenshot ${stamp(new Date())}.png`, { type: 'image/png' })], composer)
  } catch (error) {
    const isHidden = error instanceof DOMException && error.message.includes('system')
    toast(
      isHidden
        ? 'Your computer does not let this browser see the screen. Allow it in the privacy settings of the computer.'
        : 'There was nothing to see there. If the window is minimised, open it first.',
      { bad: true },
    )
  }
  composer.focus()
}

/** Null when the person chose nothing after all. */
async function look(): Promise<Blob | null> {
  const stream = await shared()
  if (!stream) return null
  try {
    return await picture(stream)
  } finally {
    for (const track of stream.getTracks()) track.stop() // or the browser goes on to share the screen
  }
}

async function shared(): Promise<MediaStream | null> {
  const wishes: DisplayMediaStreamOptions & { controller?: object } = { video: { displaySurface: 'window' } }
  if (typeof CaptureController !== 'undefined') {
    const controller = new CaptureController()
    controller.setFocusBehavior('no-focus-change') // the message is written here, not in the window that was chosen
    wishes.controller = controller
  }
  try {
    return await navigator.mediaDevices.getDisplayMedia(wishes)
  } catch (error) {
    if (error instanceof DOMException && error.name === 'NotAllowedError' && !error.message.includes('system')) return null
    throw error
  }
}

async function picture(stream: MediaStream): Promise<Blob> {
  const video = Object.assign(document.createElement('video'), { srcObject: stream, muted: true })
  await Promise.race([video.play(), wait(PATIENCE_MS).then(() => Promise.reject(new Error('Nothing came.')))])
  await wait(SETTLE_MS)
  if (!stream.active) throw new Error('It ended.') // and what is left of it is black
  const canvas = Object.assign(document.createElement('canvas'), { width: video.videoWidth, height: video.videoHeight })
  canvas.getContext('2d')!.drawImage(video, 0, 0)
  return new Promise((resolve, reject) => canvas.toBlob(blob => (blob ? resolve(blob) : reject(new Error('No picture.'))), 'image/png'))
}

const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))

/** In the time of the place, in a form that every system takes as a name. */
function stamp(at: Date): string {
  const two = (value: number) => String(value).padStart(2, '0')
  const day = [at.getFullYear(), two(at.getMonth() + 1), two(at.getDate())].join('-')
  return `${day} ${[at.getHours(), at.getMinutes(), at.getSeconds()].map(two).join('.')}`
}
