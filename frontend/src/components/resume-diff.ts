/** Pure line- and word-level diff helpers for comparing the master
 *  resume against a tailored Markdown draft. Strips pure Markdown
 *  formatting noise (**, *, #, leading bullets, --- rules, stray
 *  drawing-width lines) before comparing so only real text edits appear. */

export type DiffRowKind = 'unchanged' | 'changed' | 'added' | 'removed'

export interface WordToken {
  kind: 'same' | 'added' | 'removed'
  text: string
}

export interface DiffRow {
  kind: DiffRowKind
  before?: string
  after?: string
  words?: WordToken[]
}

export interface ResumeDiffSummary {
  rows: DiffRow[]
  modified: number
  added: number
  removed: number
  unchanged: number
}

const MD_HR_RE = /^ {0,3}([-*_])(\s*\1){2,}\s*$/
const XML_NOISE_RE = /^\s*100000\s*$/

/** Strip Markdown syntax and normalize whitespace for fair content comparison. */
export function normalizeResumeLine(raw: string): string {
  const trimmed = raw.trim()
  if (!trimmed || MD_HR_RE.test(trimmed) || XML_NOISE_RE.test(trimmed)) return ''
  let s = trimmed
  s = s.replace(/^#{1,6}\s+/, '')
  s = s.replace(/^[-*•·▪◦]\s+/, '')
  s = s.replace(/\[([^\]]*)\]\([^)]+\)/g, '$1')
  s = s.replace(/\*\*/g, '').replace(/__/g, '').replace(/`/g, '')
  s = s.replace(/\*([^*\n]+?)\*/g, '$1')
  return s.replace(/\s+/g, ' ').trim()
}

/** Normalized comparison key (case- and dash-tolerant). */
function compareKey(line: string): string {
  return line
    .replace(/[–—]/g, '-')
    .replace(/\s*[•|·]\s*/g, ' | ')
    .toLowerCase()
}

function toLines(text: string): string[] {
  const out: string[] = []
  for (const raw of text.split(/\r?\n/)) {
    const norm = normalizeResumeLine(raw)
    if (norm) out.push(norm)
  }
  return out
}

function lcsMatrix<T>(a: T[], b: T[], eq: (x: T, y: T) => boolean): number[][] {
  const m = a.length
  const n = b.length
  const dp: number[][] = Array.from({ length: m + 1 }, () => new Array<number>(n + 1).fill(0))
  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      dp[i][j] = eq(a[i], b[j]) ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }
  return dp
}

/** Word-level inline diff between a removed and replacement line. */
export function diffWords(before: string, after: string): WordToken[] {
  const a = before.split(/(\s+)/).filter((t) => t.length > 0)
  const b = after.split(/(\s+)/).filter((t) => t.length > 0)
  const dp = lcsMatrix(a, b, (x, y) => x.toLowerCase() === y.toLowerCase())
  const raw: WordToken[] = []
  let i = 0
  let j = 0
  while (i < a.length && j < b.length) {
    if (a[i].toLowerCase() === b[j].toLowerCase()) {
      raw.push({ kind: 'same', text: b[j] })
      i++
      j++
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      raw.push({ kind: 'removed', text: a[i] })
      i++
    } else {
      raw.push({ kind: 'added', text: b[j] })
      j++
    }
  }
  while (i < a.length) raw.push({ kind: 'removed', text: a[i++] })
  while (j < b.length) raw.push({ kind: 'added', text: b[j++] })

  // Coalesce adjacent tokens of the same kind for crisp spans.
  const merged: WordToken[] = []
  for (const tok of raw) {
    const prev = merged[merged.length - 1]
    if (prev && prev.kind === tok.kind) {
      prev.text += tok.text
    } else {
      merged.push({ ...tok })
    }
  }
  return merged
}

function wordSimilarity(a: string, b: string): number {
  const wa = new Set(a.toLowerCase().match(/[a-z0-9]+/g) ?? [])
  const wb = new Set(b.toLowerCase().match(/[a-z0-9]+/g) ?? [])
  if (wa.size === 0 || wb.size === 0) return 0
  let common = 0
  for (const w of wa) if (wb.has(w)) common++
  return (2 * common) / (wa.size + wb.size)
}

/** Compute normalized line diff, pairing similar adjacent remove/add runs
 *  into inline word-highlighted `changed` rows. */
export function diffResumeLines(sourceText: string, tailoredMarkdown: string): ResumeDiffSummary {
  const a = toLines(sourceText)
  const b = toLines(tailoredMarkdown)
  const aKeys = a.map(compareKey)
  const bKeys = b.map(compareKey)
  const dp = lcsMatrix(aKeys, bKeys, (x, y) => x === y)

  type RawOp = { kind: 'same' | 'removed' | 'added'; text: string }
  const ops: RawOp[] = []
  let i = 0
  let j = 0
  while (i < a.length && j < b.length) {
    if (aKeys[i] === bKeys[j]) {
      ops.push({ kind: 'same', text: b[j] })
      i++
      j++
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      ops.push({ kind: 'removed', text: a[i] })
      i++
    } else {
      ops.push({ kind: 'added', text: b[j] })
      j++
    }
  }
  while (i < a.length) ops.push({ kind: 'removed', text: a[i++] })
  while (j < b.length) ops.push({ kind: 'added', text: b[j++] })

  const rows: DiffRow[] = []
  let modified = 0
  let added = 0
  let removed = 0
  let unchanged = 0

  let idx = 0
  while (idx < ops.length) {
    if (ops[idx].kind === 'same') {
      rows.push({ kind: 'unchanged', after: ops[idx].text })
      unchanged++
      idx++
      continue
    }
    const delRun: string[] = []
    const addRun: string[] = []
    while (idx < ops.length && ops[idx].kind !== 'same') {
      if (ops[idx].kind === 'removed') delRun.push(ops[idx].text)
      else addRun.push(ops[idx].text)
      idx++
    }

    // Greedily pair similar removed+added lines into inline `changed` rows.
    const usedAdd = new Set<number>()
    const paired: { delIdx: number; addIdx: number }[] = []
    for (let di = 0; di < delRun.length; di++) {
      let bestAi = -1
      let bestSim = 0.25
      for (let ai = 0; ai < addRun.length; ai++) {
        if (usedAdd.has(ai)) continue
        const sim = wordSimilarity(delRun[di], addRun[ai])
        if (sim > bestSim) {
          bestSim = sim
          bestAi = ai
        }
      }
      if (bestAi !== -1) {
        usedAdd.add(bestAi)
        paired.push({ delIdx: di, addIdx: bestAi })
      }
    }

    const pairedDel = new Set(paired.map((p) => p.delIdx))
    const emittedAdd = new Set<number>()
    for (let di = 0; di < delRun.length; di++) {
      const match = paired.find((p) => p.delIdx === di)
      if (match) {
        emittedAdd.add(match.addIdx)
        rows.push({
          kind: 'changed',
          before: delRun[di],
          after: addRun[match.addIdx],
          words: diffWords(delRun[di], addRun[match.addIdx]),
        })
        modified++
      } else if (!pairedDel.has(di)) {
        rows.push({ kind: 'removed', before: delRun[di] })
        removed++
      }
    }
    for (let ai = 0; ai < addRun.length; ai++) {
      if (!emittedAdd.has(ai)) {
        rows.push({ kind: 'added', after: addRun[ai] })
        added++
      }
    }
  }

  return { rows, modified, added, removed, unchanged }
}
