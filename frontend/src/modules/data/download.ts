import { API, call, sentence } from '../../api/client'
import { toast } from '../../core/toasts'
import { save } from '../../ui/save'

/** Browsers download from a plain address, which cannot carry the session. It gets a key of its own that soon ends. */
export async function download(name: string, path: string): Promise<void> {
  try {
    const { key } = await call('POST /export/key')
    save(name, `${API}${path}${path.includes('?') ? '&' : '?'}key=${key}`)
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}
