// Small charts without a chart library. Every chart has a hover/focus tooltip on each mark
// and a table view, so no value is only readable by colour or by hovering.

import { useRef, useState, type FocusEvent, type PointerEvent, type ReactNode } from 'react'
import { compact } from '../format.ts'

export type Datum = { label: string; value: number; display: string; detail?: string }

// Tooltip

type Tip = { x: number; y: number; value: string; label: string }

function useTooltip() {
  const box = useRef<HTMLDivElement>(null)
  const [tip, setTip] = useState<Tip | null>(null)

  function place(x: number, y: number, d: Datum) {
    setTip({ x, y, value: d.display, label: d.detail ? `${d.label} · ${d.detail}` : d.label })
  }

  /** Event handlers for one mark's hit area: pointer and keyboard focus show the same tooltip. */
  const target = (d: Datum) => ({
    tabIndex: 0,
    'aria-label': `${d.label}: ${d.display}${d.detail ? `, ${d.detail}` : ''}`,
    onPointerMove: (e: PointerEvent<Element>) => {
      const r = box.current!.getBoundingClientRect()
      place(e.clientX - r.left, e.clientY - r.top, d)
    },
    onFocus: (e: FocusEvent<Element>) => {
      const r = box.current!.getBoundingClientRect()
      const m = e.currentTarget.getBoundingClientRect()
      place(m.left - r.left + m.width / 2, m.top - r.top, d)
    },
    onPointerLeave: () => setTip(null),
    onBlur: () => setTip(null),
  })

  const node = tip && (
    <div className="tooltip" style={{ left: tip.x, top: tip.y }} role="tooltip">
      <strong>{tip.value}</strong>
      <span>{tip.label}</span>
    </div>
  )
  return { box, target, node, active: tip?.label }
}

// Table view

export function TableView({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <details className="table-view">
      <summary>Show as table</summary>
      <table>
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((cell, j) => (
                <td key={j}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  )
}

export function ChartCard({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <figure className="chart-card">
      <figcaption>
        <h3>{title}</h3>
        {note && <p className="muted">{note}</p>}
      </figcaption>
      {children}
    </figure>
  )
}

export function Empty() {
  return <p className="muted">No data in this period.</p>
}

// Column chart: one series over time

function niceMax(value: number): number {
  if (value <= 0) return 1
  const power = 10 ** Math.floor(Math.log10(value))
  const step = [1, 2, 2.5, 5, 10].find((s) => s * power >= value)!
  return step * power
}

/** A bar with a 4px rounded data end and a square baseline end. */
function columnPath(x: number, y: number, w: number, h: number): string {
  const r = Math.min(4, h, w / 2)
  return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`
}

export function ColumnChart({ data, unit }: { data: Datum[]; unit: string }) {
  const { box, target, node, active } = useTooltip()
  if (data.length === 0) return <Empty />

  // A narrow canvas, so the 12px text stays about 12px when the chart fills a ~460px card.
  const W = 460
  const H = 200
  const left = 40
  const bottom = 24
  const top = 20
  const plotW = W - left - 8
  const plotH = H - top - bottom
  const max = niceMax(Math.max(...data.map((d) => d.value)))
  const band = plotW / data.length
  const barW = Math.max(2, Math.min(24, band - 2)) // 2px surface gap between touching bars
  const y = (v: number) => top + plotH - (Math.max(0, v) / max) * plotH
  const labelEvery = Math.ceil(data.length / 6)
  const peak = data.reduce((best, d, i) => (d.value > data[best].value ? i : best), 0)

  return (
    <div className="chart" ref={box}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${unit} by period`}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line x1={left} x2={W - 8} y1={y(max * f)} y2={y(max * f)} className={f === 0 ? 'axis' : 'grid'} />
            <text x={left - 6} y={y(max * f) + 4} textAnchor="end" className="tick">
              {compact(max * f)}
            </text>
          </g>
        ))}
        {data.map((d, i) => {
          const x = left + i * band + (band - barW) / 2
          const h = y(0) - y(d.value)
          return (
            <g key={d.label} {...target(d)} className={active?.startsWith(d.label) ? 'mark mark-on' : 'mark'}>
              <rect x={left + i * band} y={top} width={band} height={plotH} fill="transparent" />
              {h > 0 && <path d={columnPath(x, y(d.value), barW, h)} className="bar" />}
              {i === peak && (
                <text x={x + barW / 2} y={y(d.value) - 5} textAnchor="middle" className="value">
                  {d.display}
                </text>
              )}
              {i % labelEvery === 0 && (
                <text x={x + barW / 2} y={H - 8} textAnchor="middle" className="tick">
                  {d.label}
                </text>
              )}
            </g>
          )
        })}
      </svg>
      {node}
    </div>
  )
}

// Horizontal bars: ranked lists, a funnel, or meters against 100%

export function BarList({ data, meter = false }: { data: Datum[]; meter?: boolean }) {
  const { box, target, node } = useTooltip()
  if (data.length === 0) return <Empty />
  const max = meter ? 100 : Math.max(...data.map((d) => d.value), 1)

  return (
    <div className={meter ? 'bar-list meter' : 'bar-list'} ref={box}>
      {data.map((d) => (
        <div key={d.label} className="bar-row mark" {...target(d)}>
          <span className="bar-label">{d.label}</span>
          <span className="bar-track">
            <span className="bar-fill" style={{ width: `${(Math.max(0, d.value) / max) * 100}%` }} />
          </span>
          <span className="bar-value">{d.display}</span>
        </div>
      ))}
      {node}
    </div>
  )
}

// Tall segmented bar: one whole split into a few parts

const SERIES = ['var(--series-1)', 'var(--series-2)', 'var(--series-3)']

export function SegmentedBar({ data }: { data: Datum[] }) {
  const { box, target, node } = useTooltip()
  const total = data.reduce((sum, d) => sum + d.value, 0)
  if (total === 0) return <Empty />
  const parts = data.filter((d) => d.value > 0)

  return (
    <div className="chart" ref={box}>
      <div className="segmented" role="img" aria-label={parts.map((d) => `${d.label} ${d.display}`).join(', ')}>
        {parts.map((d, i) => {
          const share = d.value / total
          return (
            <span
              key={d.label}
              className="segment mark"
              style={{ flexGrow: d.value, background: SERIES[i % SERIES.length] }}
              {...target(d)}
            >
              {share >= 0.12 && d.display}
            </span>
          )
        })}
      </div>
      <ul className="chart-legend">
        {parts.map((d, i) => (
          <li key={d.label}>
            <span className="swatch" style={{ background: SERIES[i % SERIES.length] }} />
            {d.label}
          </li>
        ))}
      </ul>
      {node}
    </div>
  )
}

// Heatmap: a grid of counts, more is darker

const LEVELS = 9

export function Heatmap({
  rows,
  cols,
  value,
}: {
  rows: string[]
  cols: string[]
  value: (row: string, col: string) => number
}) {
  const { box, target, node } = useTooltip()
  const max = Math.max(0, ...rows.flatMap((r) => cols.map((c) => value(r, c))))
  if (max === 0) return <Empty />

  return (
    <div className="chart heatmap-box" ref={box}>
      <table className="heatmap">
        <thead>
          <tr>
            <th />
            {cols.map((c) => (
              <th key={c} scope="col">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r}>
              <th scope="row">{r}</th>
              {cols.map((c) => {
                const v = value(r, c)
                const level = Math.round((v / max) * (LEVELS - 1))
                const d = { label: `${r}, ${c}`, value: v, display: `${v} tickets` }
                return (
                  <td key={c} className={`heat heat-${level}`} {...target(d)}>
                    {v > 0 ? compact(v) : ''}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
      {node}
    </div>
  )
}
