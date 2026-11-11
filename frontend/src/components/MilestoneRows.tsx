import { toWei } from '../lib/format'

export interface MilestoneDraft {
  title: string
  description: string
  amount: string // ETH, as typed
  days: string
}

export const emptyMilestone = (): MilestoneDraft => ({ title: '', description: '', amount: '', days: '3' })

/** Converts drafts to the API shape, or returns a message naming the first problem. */
export function milestonePayload(rows: MilestoneDraft[]): { items?: object[]; error?: string } {
  const items = []
  for (const [index, row] of rows.entries()) {
    const amount_wei = toWei(row.amount)
    const days = Number(row.days)
    if (row.title.trim().length < 2) return { error: `Milestone ${index + 1} needs a title` }
    if (!amount_wei) return { error: `Milestone ${index + 1} needs an amount in ETH, for example 0.05` }
    if (!Number.isInteger(days) || days < 1 || days > 365) return { error: `Milestone ${index + 1}: delivery time must be 1 to 365 days` }
    items.push({ title: row.title.trim(), description: row.description.trim(), amount_wei, delivery_days: days })
  }
  return { items }
}

export function MilestoneRows({ rows, onChange, single }: { rows: MilestoneDraft[]; onChange: (rows: MilestoneDraft[]) => void; single?: boolean }) {
  const update = (index: number, patch: Partial<MilestoneDraft>) => onChange(rows.map((row, i) => (i === index ? { ...row, ...patch } : row)))
  return (
    <div className="milestone-rows">
      {rows.map((row, index) => (
        <div className="milestone-row" key={index}>
          {!single && <span className="step-number">{index + 1}</span>}
          <div className="milestone-row-fields">
            <input aria-label={`Milestone ${index + 1} title`} placeholder="What is delivered, e.g. First draft" value={row.title} maxLength={160} onChange={(e) => update(index, { title: e.target.value })} />
            <div className="row">
              <label className="inline-field"><input aria-label={`Milestone ${index + 1} amount in ETH`} inputMode="decimal" placeholder="0.05" value={row.amount} onChange={(e) => update(index, { amount: e.target.value })} /><span>ETH</span></label>
              <label className="inline-field"><input aria-label={`Milestone ${index + 1} delivery days`} inputMode="numeric" value={row.days} onChange={(e) => update(index, { days: e.target.value })} /><span>days</span></label>
            </div>
            <textarea aria-label={`Milestone ${index + 1} details`} rows={2} placeholder="Details (optional)" value={row.description} maxLength={3000} onChange={(e) => update(index, { description: e.target.value })} />
          </div>
          {!single && rows.length > 1 && <button type="button" className="icon-button" aria-label={`Remove milestone ${index + 1}`} onClick={() => onChange(rows.filter((_, i) => i !== index))}>✕</button>}
        </div>
      ))}
      {!single && rows.length < 20 && <button type="button" className="link" onClick={() => onChange([...rows, emptyMilestone()])}>+ Add a milestone</button>}
    </div>
  )
}
