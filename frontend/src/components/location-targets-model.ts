export const US_STATES: readonly { code: string; name: string }[] = [
  { code: 'AL', name: 'Alabama' }, { code: 'AK', name: 'Alaska' },
  { code: 'AZ', name: 'Arizona' }, { code: 'AR', name: 'Arkansas' },
  { code: 'CA', name: 'California' }, { code: 'CO', name: 'Colorado' },
  { code: 'CT', name: 'Connecticut' }, { code: 'DE', name: 'Delaware' },
  { code: 'DC', name: 'District of Columbia' }, { code: 'FL', name: 'Florida' },
  { code: 'GA', name: 'Georgia' }, { code: 'HI', name: 'Hawaii' },
  { code: 'ID', name: 'Idaho' }, { code: 'IL', name: 'Illinois' },
  { code: 'IN', name: 'Indiana' }, { code: 'IA', name: 'Iowa' },
  { code: 'KS', name: 'Kansas' }, { code: 'KY', name: 'Kentucky' },
  { code: 'LA', name: 'Louisiana' }, { code: 'ME', name: 'Maine' },
  { code: 'MD', name: 'Maryland' }, { code: 'MA', name: 'Massachusetts' },
  { code: 'MI', name: 'Michigan' }, { code: 'MN', name: 'Minnesota' },
  { code: 'MS', name: 'Mississippi' }, { code: 'MO', name: 'Missouri' },
  { code: 'MT', name: 'Montana' }, { code: 'NE', name: 'Nebraska' },
  { code: 'NV', name: 'Nevada' }, { code: 'NH', name: 'New Hampshire' },
  { code: 'NJ', name: 'New Jersey' }, { code: 'NM', name: 'New Mexico' },
  { code: 'NY', name: 'New York' }, { code: 'NC', name: 'North Carolina' },
  { code: 'ND', name: 'North Dakota' }, { code: 'OH', name: 'Ohio' },
  { code: 'OK', name: 'Oklahoma' }, { code: 'OR', name: 'Oregon' },
  { code: 'PA', name: 'Pennsylvania' }, { code: 'RI', name: 'Rhode Island' },
  { code: 'SC', name: 'South Carolina' }, { code: 'SD', name: 'South Dakota' },
  { code: 'TN', name: 'Tennessee' }, { code: 'TX', name: 'Texas' },
  { code: 'UT', name: 'Utah' }, { code: 'VT', name: 'Vermont' },
  { code: 'VA', name: 'Virginia' }, { code: 'WA', name: 'Washington' },
  { code: 'WV', name: 'West Virginia' }, { code: 'WI', name: 'Wisconsin' },
  { code: 'WY', name: 'Wyoming' },
]

const NAME_TO_CODE = new Map(US_STATES.map((s) => [s.name.toLowerCase(), s.code]))
const CODE_SET = new Set(US_STATES.map((s) => s.code))
const AMBIGUOUS_CODES = new Set([
  'AL', 'DE', 'HI', 'ID', 'IL', 'IN', 'LA', 'MA', 'ME', 'MO', 'MS',
  'NE', 'OH', 'OK', 'OR', 'PA',
])

const SECTION_RE = /^\s*(remote|hybrid|in[-\s]?person|onsite|on[-\s]?site)\s*[:：]\s*(.*)$/i
const US_WIDE_RE = /^(?:us|usa|u\.s\.?a?\.?|united states|nationwide|us[-\s]?wide|anywhere(?:\s+in\s+(?:the\s+)?(?:us|usa|united states))?)$/i
const REGION_SEP_RE = /\s+[—–]\s+|\s+-\s+|\s*:\s*/

export interface Tier {
  usWide: boolean
  states: Set<string>
  /** Raw place entries, "; "-separated ("Dallas, TX; Denver, CO"). */
  places: string
}

export interface Targeting {
  remote: Tier
  hybrid: Tier
  onsite: Tier
  /** Lines that aren't structured sections — passed through verbatim. */
  custom: string
}

const emptyTier = (): Tier => ({ usWide: false, states: new Set(), places: '' })

function stateCode(token: string): string | null {
  const t = token.trim()
  const upper = t.toUpperCase()
  if (CODE_SET.has(upper)) {
    if (AMBIGUOUS_CODES.has(upper) && t !== upper) return null
    return upper
  }
  return NAME_TO_CODE.get(t.toLowerCase()) ?? null
}

function parseItem(item: string): { code: string | null; place: string | null } {
  const s = item.trim()
  if (!s) return { code: null, place: null }
  const parts = s.split(REGION_SEP_RE)
  if (parts.length === 2) {
    const head = stateCode(parts[0])
    if (head) return { code: head, place: parts[1].trim() || null }
    const tail = stateCode(parts[1])
    if (tail) return { code: tail, place: parts[0].trim() || null }
    return { code: null, place: s }
  }
  const comps = s.split(',').map((c) => c.trim()).filter(Boolean)
  if (comps.length > 1) {
    const tail = stateCode(comps[comps.length - 1])
    const headsAreStates = comps.slice(0, -1).every((c) => stateCode(c) !== null)
    if (tail && !headsAreStates) {
      return { code: tail, place: comps.slice(0, -1).join(', ') }
    }
    const first = stateCode(comps[0])
    if (first) return { code: first, place: comps.slice(1).join(', ') || null }
    return { code: null, place: s }
  }
  const code = stateCode(s)
  return code ? { code, place: null } : { code: null, place: s }
}

export function parseTargeting(value: string): Targeting {
  const model: Targeting = {
    remote: emptyTier(),
    hybrid: emptyTier(),
    onsite: emptyTier(),
    custom: '',
  }
  const customLines: string[] = []
  const placeLists: Record<'remote' | 'hybrid' | 'onsite', string[]> = {
    remote: [],
    hybrid: [],
    onsite: [],
  }
  for (const line of value.split('\n')) {
    const m = SECTION_RE.exec(line)
    if (!m) {
      if (line.trim()) customLines.push(line)
      continue
    }
    const kind = m[1].toLowerCase().replace(/[-\s]/g, '')
    const key = kind === 'remote' ? 'remote' : kind === 'hybrid' ? 'hybrid' : 'onsite'
    const tier = model[key]
    for (const raw of m[2].split(';')) {
      const item = raw.trim()
      if (!item) continue
      if (key === 'remote' && US_WIDE_RE.test(item)) {
        tier.usWide = true
        continue
      }
      const { code, place } = parseItem(item)
      if (code) tier.states.add(code)
      if (place) placeLists[key].push(place)
    }
  }
  for (const key of ['remote', 'hybrid', 'onsite'] as const) {
    model[key].places = placeLists[key].join('; ')
  }
  model.custom = customLines.join('\n')
  return model
}

export function serializeTargeting(model: Targeting): string {
  const lines: string[] = []
  const emit = (header: string, tier: Tier) => {
    const items: string[] = []
    if (tier.usWide) items.push('US')
    items.push(...[...tier.states].sort())
    for (const p of tier.places.split(';')) {
      const place = p.trim()
      if (place) items.push(place)
    }
    if (items.length) lines.push(`${header}: ${items.join('; ')}`)
  }
  emit('Remote', model.remote)
  emit('Hybrid', model.hybrid)
  emit('In-Person', model.onsite)
  if (model.custom.trim()) lines.push(model.custom.trim())
  return lines.join('\n')
}

/** One-line summary of a targeting string for collapsed UI. */
export function summarizeTargeting(value: string): { summary: string; count: number } {
  const model = parseTargeting(value)
  const parts: string[] = []
  let count = 0
  const emit = (label: string, tier: Tier) => {
    const items = [
      ...(tier.usWide ? ['US'] : []),
      ...[...tier.states].sort(),
      ...tier.places.split(';').map((p) => p.trim()).filter(Boolean),
    ]
    if (items.length) {
      parts.push(`${label}: ${items.join(', ')}`)
      count += items.length
    }
  }
  emit('Remote', model.remote)
  emit('Hybrid', model.hybrid)
  emit('In-Person', model.onsite)
  if (model.custom.trim()) {
    parts.push('Custom')
    count += 1
  }
  return { summary: parts.join(' · '), count }
}
