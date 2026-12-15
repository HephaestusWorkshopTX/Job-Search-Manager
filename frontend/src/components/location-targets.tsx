import { useMemo, useState } from 'react'
import {
  US_STATES,
  parseTargeting,
  serializeTargeting,
  type Targeting,
  type Tier,
} from './location-targets-model'

// ── UI ─────────────────────────────────────────────────────────────────────

const INPUT_CLASS =
  'w-full rounded-md bg-neutral-900 px-2 py-1 text-sm text-neutral-200 outline-none focus:ring-1 focus:ring-sky-500'

function StateGrid({
  selected,
  onToggle,
}: {
  selected: ReadonlySet<string>
  onToggle: (code: string) => void
}) {
  const [filter, setFilter] = useState('')
  const needle = filter.trim().toLowerCase()
  const shown = needle
    ? US_STATES.filter(
        (s) =>
          s.name.toLowerCase().includes(needle) ||
          s.code.toLowerCase() === needle,
      )
    : US_STATES
  return (
    <div>
      <input
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
        placeholder="Filter states…"
        className={`${INPUT_CLASS} mb-1`}
      />
      <div className="grid max-h-36 grid-cols-2 gap-0.5 overflow-y-auto rounded-md border border-neutral-800 p-1 sm:grid-cols-3">
        {shown.map((s) => (
          <label
            key={s.code}
            className="flex cursor-pointer items-center gap-1.5 rounded px-1.5 py-0.5 text-xs text-neutral-300 hover:bg-neutral-800/50"
          >
            <input
              type="checkbox"
              checked={selected.has(s.code)}
              onChange={() => onToggle(s.code)}
              className="accent-sky-500"
            />
            {s.name}
          </label>
        ))}
        {shown.length === 0 && (
          <span className="px-1.5 py-0.5 text-xs text-neutral-500">No matches</span>
        )}
      </div>
    </div>
  )
}

function TierEditor({
  legend,
  tier,
  showUsWide,
  showPlaces,
  onChange,
}: {
  legend: string
  tier: Tier
  showUsWide: boolean
  showPlaces: boolean
  onChange: (next: Tier) => void
}) {
  const patch = (p: Partial<Tier>) => onChange({ ...tier, ...p })
  const toggleState = (code: string) => {
    const next = new Set(tier.states)
    if (next.has(code)) next.delete(code)
    else next.add(code)
    patch({ states: next })
  }
  return (
    <fieldset className="rounded-lg border border-neutral-800 p-3">
      <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-neutral-500">
        {legend}
      </legend>
      <div className="flex flex-col gap-2">
        {showUsWide && (
          <label className="flex cursor-pointer items-center gap-2 text-sm text-neutral-300">
            <input
              type="checkbox"
              checked={tier.usWide}
              onChange={(e) => patch({ usWide: e.target.checked })}
              className="accent-sky-500"
            />
            US — anywhere
          </label>
        )}
        <StateGrid selected={tier.states} onToggle={toggleState} />
        {showPlaces && (
          <input
            value={tier.places}
            onChange={(e) => patch({ places: e.target.value })}
            placeholder="Cities / metro areas — e.g. Dallas, TX; Denver, CO"
            className={INPUT_CLASS}
          />
        )}
      </div>
    </fieldset>
  )
}

export function LocationTargets({
  value,
  onChange,
}: {
  value: string
  onChange: (v: string) => void
}) {
  const model = useMemo(() => parseTargeting(value), [value])
  const update = (patch: Partial<Targeting>) =>
    onChange(serializeTargeting({ ...model, ...patch }))

  return (
    <div className="flex flex-col gap-3">
      <TierEditor
        legend="Remote"
        tier={model.remote}
        showUsWide
        showPlaces={false}
        onChange={(t) => update({ remote: t })}
      />
      <TierEditor
        legend="Hybrid"
        tier={model.hybrid}
        showUsWide={false}
        showPlaces
        onChange={(t) => update({ hybrid: t })}
      />
      <TierEditor
        legend="In-Person"
        tier={model.onsite}
        showUsWide={false}
        showPlaces
        onChange={(t) => update({ onsite: t })}
      />
      <div>
        <label className="flex flex-col gap-1 text-xs text-neutral-400">
          Custom locations
          <textarea
            value={model.custom}
            onChange={(e) => update({ custom: e.target.value })}
            placeholder={
              'Anything else — e.g. "Remote - US; Denver, CO + ~45 min drive radius"\n(one section per line)'
            }
            rows={2}
            className={INPUT_CLASS}
          />
        </label>
        <p className="mt-1 text-xs text-neutral-600">
          Custom text uses the same parsing rules as before — use it for
          anything the tiers don't cover.
        </p>
      </div>
    </div>
  )
}
