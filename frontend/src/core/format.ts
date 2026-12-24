const DAY = 86_400_000

/** Midnight at the start of this day, where the person is. */
export function dayOf(time: number | Date): number {
  const day = new Date(time)
  return new Date(day.getFullYear(), day.getMonth(), day.getDate()).getTime()
}

/** The group a chat is listed under. Counts days as people do, not 24 hours. */
export function dayGroup(date: string, now = Date.now()): string {
  const days = Math.round((dayOf(now) - dayOf(Date.parse(date))) / DAY)
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  if (days < 7) return 'Previous 7 days'
  if (days < 30) return 'Previous 30 days'
  const then = new Date(date)
  const sameYear = then.getFullYear() === new Date(now).getFullYear()
  return then.toLocaleDateString(undefined, sameYear ? { month: 'long' } : { month: 'long', year: 'numeric' })
}

/** "2 minutes ago" for today, then the day. */
export function ago(date: string, now = Date.now()): string {
  const seconds = Math.max(0, (now - Date.parse(date)) / 1000)
  if (seconds < 60) return 'just now'
  const relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })
  if (seconds < 3600) return relative.format(-Math.round(seconds / 60), 'minute')
  if (dayOf(now) === dayOf(Date.parse(date))) return relative.format(-Math.round(seconds / 3600), 'hour')
  const days = Math.round((dayOf(now) - dayOf(Date.parse(date))) / DAY)
  if (days < 7) return relative.format(-days, 'day')
  return new Date(date).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

/** "6 seconds", "2 min 5 s". */
export function duration(ms: number): string {
  const seconds = Math.round(ms / 1000)
  if (seconds < 1) return 'a moment'
  if (seconds === 1) return '1 second'
  if (seconds < 60) return `${seconds} seconds`
  const rest = seconds % 60
  return `${Math.floor(seconds / 60)} min${rest ? ` ${rest} s` : ''}`
}

export function bytes(size: number): string {
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let unit = 0
  while (size >= 1000 && unit < units.length - 1) {
    size /= 1000
    unit++
  }
  return `${size.toLocaleString(undefined, { maximumFractionDigits: size < 10 && unit > 0 ? 1 : 0 })} ${units[unit]}`
}

/** 950, 12k, 1.2M: for sizes nobody needs exactly. */
export function short(count: number): string {
  if (count < 1000) return String(count)
  const [value, unit] = count < 999_500 ? [count / 1000, 'k'] : [count / 1_000_000, 'M']
  return `${value.toLocaleString(undefined, { maximumFractionDigits: value < 10 ? 1 : 0 })}${unit}`
}

export function dollars(amount: number): string {
  if (amount > 0 && amount < 0.01) return 'under 1¢'
  return amount.toLocaleString(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: 2 })
}

/** "1 file", "3 files". */
export function many(count: number, one: string, more = `${one}s`): string {
  return `${count.toLocaleString()} ${count === 1 ? one : more}`
}
