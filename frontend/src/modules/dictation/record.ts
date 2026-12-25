// The microphone, and what it picks up.

/** Speech needs no more, and a small recording is with the model sooner. */
const BITS_PER_SECOND = 32_000
/** What models that listen work with. */
const WAV_RATE = 16_000

export interface Recording {
  /** How loud it is right now, from 0 to 1. */
  level(): number
  stop(): void
  /** All of it, once it was stopped or the microphone was pulled out. */
  whole: Promise<Blob>
}

/** The browser asks the person first, unless they have answered before. */
export async function record(): Promise<Recording> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } })
  try {
    return listenTo(stream)
  } catch (error) {
    letGo(stream)
    throw error
  }
}

/** Else the browser goes on to say that it listens, and it does. */
function letGo(stream: MediaStream): void {
  for (const track of stream.getTracks()) track.stop()
}

function listenTo(stream: MediaStream): Recording {
  const recorder = new MediaRecorder(stream, { audioBitsPerSecond: BITS_PER_SECOND })
  const context = new AudioContext()
  const ear = context.createAnalyser()
  context.createMediaStreamSource(stream).connect(ear)
  const samples = new Float32Array(ear.fftSize)

  const pieces: Blob[] = []
  recorder.addEventListener('dataavailable', ({ data }) => pieces.push(data))
  const whole = new Promise<Blob>(done => {
    recorder.addEventListener('stop', () => {
      letGo(stream)
      void context.close()
      done(new Blob(pieces, { type: recorder.mimeType || pieces[0]?.type })) // it may not know its own any more once it has ended
    })
  })
  recorder.start()
  return {
    whole,
    stop: () => recorder.state === 'inactive' || recorder.stop(),
    level() {
      ear.getFloatTimeDomainData(samples)
      const power = samples.reduce((sum, sample) => sum + sample * sample, 0) / samples.length
      return Math.min(1, 1.6 * power ** 0.25) // ears hear in steps like these, so quiet speech shows as well
    },
  }
}

/** The same as a WAV file, which everything that listens can read. */
export async function asWav(recording: Blob): Promise<Blob> {
  // What a context decodes comes out at its own rate.
  const context = new OfflineAudioContext(1, 1, WAV_RATE)
  const sound = await context.decodeAudioData(await recording.arrayBuffer())
  const heard = sound.getChannelData(0)
  const samples = new Int16Array(heard.length)
  // One by one: `Int16Array.from` would hold up the page for two seconds after ten minutes of speech.
  for (let at = 0; at < heard.length; at++) samples[at] = Math.max(-1, Math.min(1, heard[at]!)) * 0x7fff
  return new Blob([headerFor(samples.byteLength), samples], { type: 'audio/wav' })
}

function headerFor(bytes: number): ArrayBuffer {
  const header = new DataView(new ArrayBuffer(44))
  const word = (at: number, text: string) => [...text].forEach((letter, index) => header.setUint8(at + index, letter.charCodeAt(0)))
  word(0, 'RIFF')
  header.setUint32(4, 36 + bytes, true)
  word(8, 'WAVEfmt ')
  header.setUint32(16, 16, true) // bytes until "data"
  header.setUint16(20, 1, true) // not packed
  header.setUint16(22, 1, true) // one channel
  header.setUint32(24, WAV_RATE, true)
  header.setUint32(28, WAV_RATE * 2, true) // bytes per second
  header.setUint16(32, 2, true) // bytes per sample
  header.setUint16(34, 16, true) // bits per sample
  word(36, 'data')
  header.setUint32(40, bytes, true)
  return header.buffer
}
