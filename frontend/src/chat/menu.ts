import type { Chat } from '../api/types'
import { slot } from '../core/registry'
import type { MenuItem } from '../ui/menu'

/** What can be done with these chats. The dangerous things come last, behind a line. */
export function chatItems(chats: Chat[]): MenuItem[] {
  const fits = slot('chatAction').filter(action => (chats.length === 1 || action.many) && (action.when?.(chats) ?? true))
  const items = (danger: boolean) =>
    fits
      .filter(action => Boolean(action.danger) === danger)
      .map(({ name, run }) => ({ name: typeof name === 'string' ? name : name(chats), danger, run: () => run(chats) }))
  const [safe, dangerous] = [items(false), items(true)]
  return safe.length && dangerous.length ? [...safe, 'line', ...dangerous] : [...safe, ...dangerous]
}
