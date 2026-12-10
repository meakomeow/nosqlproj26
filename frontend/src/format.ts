// Dates and money as the cinema shows them: in the cinemas' time zone, whatever the browser's.

export const TIME_ZONE = 'Europe/Vilnius'

const time = new Intl.DateTimeFormat('en-GB', { timeZone: TIME_ZONE, hour: '2-digit', minute: '2-digit' })
const dateTime = new Intl.DateTimeFormat('en-GB', {
  timeZone: TIME_ZONE,
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
})
const day = new Intl.DateTimeFormat('en-CA', { timeZone: TIME_ZONE }) // en-CA formats as YYYY-MM-DD

export const formatTime = (iso: string) => time.format(new Date(iso))
export const formatDateTime = (iso: string) => dateTime.format(new Date(iso))

/** A date in the cinemas' time zone as YYYY-MM-DD, `days` from today. */
export function localDate(days = 0): string {
  return day.format(new Date(Date.now() + days * 86_400_000))
}

const money = new Intl.NumberFormat('en-IE', { style: 'currency', currency: 'EUR' })

/** €1,234.50 */
export const euro = (amount: string | number) => money.format(Number(amount))

/** Every period start from `from` to `to` (YYYY-MM-DD), so periods without data show as zero. */
export function periodsBetween(from: string, to: string, period: 'day' | 'week' | 'month'): string[] {
  const start = new Date(`${from}T00:00:00Z`)
  if (period === 'week') start.setUTCDate(start.getUTCDate() - ((start.getUTCDay() + 6) % 7)) // back to Monday
  if (period === 'month') start.setUTCDate(1)
  const end = new Date(`${to}T00:00:00Z`)
  const keys: string[] = []
  for (const d = start; d <= end; ) {
    keys.push(d.toISOString().slice(0, 10))
    if (period === 'day') d.setUTCDate(d.getUTCDate() + 1)
    else if (period === 'week') d.setUTCDate(d.getUTCDate() + 7)
    else d.setUTCMonth(d.getUTCMonth() + 1)
  }
  return keys
}

/** 1,284 / 12.9K / 4.2M */
export function compact(value: number): string {
  return new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(value)
}
