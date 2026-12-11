import { useState } from 'react'
import { api } from '../api.ts'
import { BarList, ChartCard, ColumnChart, Heatmap, SegmentedBar, TableView, type Datum } from '../components/charts.tsx'
import { ErrorNote, Loading } from '../components/common.tsx'
import { useLoad } from '../useLoad.ts'
import { compact, euro, localDate, periodsBetween } from '../format.ts'
import type {
  AudienceReport,
  FunnelReport,
  OccupancyReport,
  PopularReport,
  RegistrationReport,
  SalesReport,
  TicketPriceReport,
} from '../types.ts'

type Period = 'day' | 'week' | 'month'
type OccupancyBy = 'weekday' | 'hour' | 'hall' | 'screening'

const RANGES = [7, 30, 90] as const

async function loadReports(from: string, to: string, period: Period, occupancyBy: OccupancyBy) {
  const range = { from, to }
  const [sales, occupancy, popular, funnel, prices, audience, registrations] = await Promise.all([
    api<SalesReport>('/admin/reports/sales', { query: { ...range, period } }),
    api<OccupancyReport>('/admin/reports/occupancy', { query: { ...range, by: occupancyBy } }),
    api<PopularReport>('/admin/reports/popular', { query: { ...range, limit: 8 } }),
    api<FunnelReport>('/admin/reports/funnel', { query: range }),
    api<TicketPriceReport>('/admin/reports/ticket-prices', { query: range }),
    api<AudienceReport>('/admin/reports/audience', { query: range }),
    api<RegistrationReport>('/admin/reports/registrations', { query: { ...range, period } }),
  ])
  return { sales, occupancy, popular, funnel, prices, audience, registrations }
}

/** Totals of each period, with a zero row for periods that sold nothing. */
function salesByPeriod(report: SalesReport, period: Period): { period: string; tickets: number; revenue: number }[] {
  const totals = new Map(
    periodsBetween(report.date_from, report.date_to, period).map((p) => [p, { period: p, tickets: 0, revenue: 0 }]),
  )
  for (const row of report.rows) {
    const t = totals.get(row.period) ?? { period: row.period, tickets: 0, revenue: 0 }
    t.tickets += row.tickets // the report can also be split by cinema or movie: add those up
    t.revenue += Number(row.revenue)
    totals.set(row.period, t)
  }
  return [...totals.values()].sort((a, b) => a.period.localeCompare(b.period))
}

function registrationsByPeriod(report: RegistrationReport, period: Period): { period: string; registrations: number }[] {
  const counts = new Map(report.rows.map((row) => [row.period, row.registrations]))
  return periodsBetween(report.date_from, report.date_to, period).map((p) => ({
    period: p,
    registrations: counts.get(p) ?? 0,
  }))
}

const AGE_ORDER = ['under 18', '18-24', '25-34', '35-44', '45-54', '55+']

export function ReportsPage() {
  const [days, setDays] = useState<(typeof RANGES)[number]>(30)
  const [period, setPeriod] = useState<Period>('day')
  const [occupancyBy, setOccupancyBy] = useState<OccupancyBy>('weekday')
  const reports = useLoad(
    () => loadReports(localDate(-(days - 1)), localDate(), period, occupancyBy),
    [days, period, occupancyBy],
  )

  const r = reports.data
  const sales = r ? salesByPeriod(r.sales, period) : []
  const registrations = r ? registrationsByPeriod(r.registrations, period) : []
  const totalTickets = sales.reduce((s, p) => s + p.tickets, 0)
  const totalRevenue = sales.reduce((s, p) => s + p.revenue, 0)

  return (
    <section className="reports">
      <h1>Reports</h1>
      <div className="filters">
        <div className="chips" role="group" aria-label="Date range">
          {RANGES.map((d) => (
            <button key={d} type="button" className={d === days ? 'chip chip-on' : 'chip'} onClick={() => setDays(d)}>
              Last {d} days
            </button>
          ))}
        </div>
        <label>
          Group by
          <select value={period} onChange={(e) => setPeriod(e.target.value as Period)}>
            <option value="day">Day</option>
            <option value="week">Week</option>
            <option value="month">Month</option>
          </select>
        </label>
      </div>

      <ErrorNote>{reports.error}</ErrorNote>
      <Loading when={reports.loading && !r} />
      {r && (
        // While new numbers load, the old ones stay on screen, dimmed.
        <div className={reports.loading ? 'report-grid refreshing' : 'report-grid'}>
          <div className="kpis">
            <Kpi label="Tickets sold (net)" value={totalTickets.toLocaleString('en')} />
            <Kpi label="Revenue (net)" value={euro(totalRevenue)} />
            <Kpi label="Average order total" value={r.prices.average_order_total ? euro(r.prices.average_order_total) : '–'} />
            <Kpi label="Holds never bought" value={`${r.funnel.abandoned_percent}%`} />
          </div>

          <ChartCard title={`Revenue by ${period}`} note="Purchases minus refunds, in the cinemas' time zone">
            <ColumnChart
              unit="Revenue"
              data={sales.map((p) => ({
                label: p.period.slice(5),
                value: p.revenue,
                display: euro(p.revenue),
                detail: `${p.tickets} tickets`,
              }))}
            />
            <TableView
              head={['Period', 'Tickets', 'Revenue']}
              rows={sales.map((p) => [p.period, p.tickets, euro(p.revenue)])}
            />
          </ChartCard>

          <ChartCard title="Occupancy" note="Share of seats sold">
            <div className="chips" role="group" aria-label="Occupancy by">
              {(['weekday', 'hour', 'hall', 'screening'] as OccupancyBy[]).map((by) => (
                <button
                  key={by}
                  type="button"
                  className={by === occupancyBy ? 'chip chip-on' : 'chip'}
                  onClick={() => setOccupancyBy(by)}
                >
                  By {by}
                </button>
              ))}
            </div>
            <BarList
              meter
              data={r.occupancy.rows.slice(0, 24).map((row) => ({
                label: row.label,
                value: row.occupancy_percent,
                display: `${row.occupancy_percent}%`,
                detail: `${row.sold} of ${row.seats} seats, ${row.screenings} screenings`,
              }))}
            />
            <TableView
              head={['', 'Screenings', 'Seats', 'Sold', 'Occupancy']}
              rows={r.occupancy.rows.map((row) => [row.label, row.screenings, row.seats, row.sold, `${row.occupancy_percent}%`])}
            />
          </ChartCard>

          <ChartCard title="Most popular movies" note="Tickets sold">
            <BarList
              data={r.popular.movies.map((m) => ({
                label: m.title ?? 'Deleted movie',
                value: m.tickets,
                display: compact(m.tickets),
                detail: euro(m.revenue),
              }))}
            />
            <TableView
              head={['Movie', 'Tickets', 'Revenue']}
              rows={r.popular.movies.map((m) => [m.title ?? m.movie_id, m.tickets, euro(m.revenue)])}
            />
          </ChartCard>

          <ChartCard title="Most popular genres" note="Tickets sold; a movie counts for each of its genres">
            <BarList
              data={r.popular.genres.map((g) => ({ label: g.genre, value: g.tickets, display: compact(g.tickets) }))}
            />
            <TableView head={['Genre', 'Tickets']} rows={r.popular.genres.map((g) => [g.genre, g.tickets])} />
          </ChartCard>

          <ChartCard title="Conversion funnel" note="Movie page views, seat holds and purchases">
            <BarList data={funnel(r.funnel)} />
            <TableView
              head={['Step', 'Count']}
              rows={[
                ['Movie views', r.funnel.movie_views],
                ['Seat holds', r.funnel.holds],
                ['Purchases', r.funnel.purchases],
                ['Holds never bought', `${r.funnel.holds_without_purchase} (${r.funnel.abandoned_percent}%)`],
              ]}
            />
          </ChartCard>

          <ChartCard title="Seat types sold" note={`${r.prices.tickets.toLocaleString('en')} tickets`}>
            <SegmentedBar
              data={r.prices.seat_types.map((s) => ({
                label: s.seat_type,
                value: s.tickets,
                display: `${s.percent}%`,
                detail: `${s.tickets} tickets`,
              }))}
            />
            <TableView
              head={['Seat type', 'Tickets', 'Share']}
              rows={r.prices.seat_types.map((s) => [s.seat_type, s.tickets, `${s.percent}%`])}
            />
          </ChartCard>

          <ChartCard title="Audience by age group and genre" note="Tickets sold">
            <AudienceHeatmap report={r.audience} />
          </ChartCard>

          <ChartCard title={`New registrations by ${period}`}>
            <ColumnChart
              unit="Registrations"
              data={registrations.map((row) => ({
                label: row.period.slice(5),
                value: row.registrations,
                display: String(row.registrations),
                detail: row.period,
              }))}
            />
            <TableView
              head={['Period', 'Registrations']}
              rows={registrations.map((row) => [row.period, row.registrations])}
            />
          </ChartCard>
        </div>
      )}
    </section>
  )
}

function funnel(f: FunnelReport): Datum[] {
  const share = (n: number) => (f.movie_views ? `${Math.round((100 * n) / f.movie_views)}% of views` : undefined)
  return [
    { label: 'Movie views', value: f.movie_views, display: compact(f.movie_views) },
    { label: 'Seat holds', value: f.holds, display: compact(f.holds), detail: share(f.holds) },
    { label: 'Purchases', value: f.purchases, display: compact(f.purchases), detail: share(f.purchases) },
  ]
}

function AudienceHeatmap({ report }: { report: AudienceReport }) {
  const counts = new Map(report.rows.map((row) => [`${row.age_group}|${row.genre}`, row.tickets]))
  const genreTotals = new Map<string, number>()
  for (const row of report.rows) genreTotals.set(row.genre, (genreTotals.get(row.genre) ?? 0) + row.tickets)
  // The 6 biggest genres keep the grid readable; the table view has all of them.
  const genres = [...genreTotals.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6).map(([g]) => g)
  const present = new Set(report.rows.map((row) => row.age_group))
  const ages = [...AGE_ORDER.filter((a) => present.has(a)), ...[...present].filter((a) => !AGE_ORDER.includes(a))]

  return (
    <>
      <Heatmap rows={ages} cols={genres} value={(age, genre) => counts.get(`${age}|${genre}`) ?? 0} />
      <TableView
        head={['Age group', 'Genre', 'Tickets']}
        rows={report.rows.map((row) => [row.age_group, row.genre, row.tickets])}
      />
    </>
  )
}

function Kpi({ label, value }: { label: string; value: string }) {
  return (
    <div className="kpi">
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{value}</span>
    </div>
  )
}
