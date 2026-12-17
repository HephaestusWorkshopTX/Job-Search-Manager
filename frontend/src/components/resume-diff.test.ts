import { describe, expect, it } from 'vitest'
import { diffResumeLines, diffWords, normalizeResumeLine } from './resume-diff'

describe('normalizeResumeLine', () => {
  it('strips markdown formatting and stray XML noise without losing text', () => {
    expect(normalizeResumeLine('### **Experience**')).toBe('Experience')
    expect(normalizeResumeLine('* **Lead Engineer:** Built pipelines')).toBe(
      'Lead Engineer: Built pipelines',
    )
    expect(normalizeResumeLine('---')).toBe('')
    expect(normalizeResumeLine('100000')).toBe('')
  })
})

describe('diffResumeLines', () => {
  it('ignores markdown decoration differences and highlights only real edits', () => {
    const source = [
      'Alex Rivera',
      'PROFESSIONAL EXPERIENCE',
      'Senior Engineer',
      'Acme Labs • Aug 2020 – May 2025 • Austin, TX',
      '- Led cross-functional software delivery',
      '- Mentored junior engineers',
    ].join('\n')

    const tailored = [
      '# Alex Rivera',
      '---',
      '### PROFESSIONAL EXPERIENCE',
      '**Senior Engineer**',
      '*Acme Labs* • Aug 2020 - May 2025 • Austin, TX',
      '* Led cross-functional software delivery and risk registers',
      '* Mentored junior engineers',
    ].join('\n')

    const res = diffResumeLines(source, tailored)
    expect(res.modified).toBe(1)
    expect(res.added).toBe(0)
    expect(res.removed).toBe(0)
    expect(res.unchanged).toBe(5)

    const changed = res.rows.find((r) => r.kind === 'changed')
    expect(changed).toBeDefined()
    expect(changed?.words?.some((w) => w.kind === 'added' && w.text.includes('risk registers'))).toBe(
      true,
    )
  })

  it('tracks standalone additions and removals cleanly', () => {
    const res = diffResumeLines('Alpha\nBeta\nGamma', 'Alpha\nDelta\nGamma')
    expect(res.unchanged).toBe(2)
    expect(res.added + res.removed + res.modified).toBeGreaterThan(0)
  })
})

describe('diffWords', () => {
  it('marks added and removed words inline', () => {
    const tokens = diffWords('Built data pipelines', 'Built clinical data pipelines')
    expect(tokens.some((t) => t.kind === 'added' && t.text.includes('clinical'))).toBe(true)
    expect(tokens.some((t) => t.kind === 'same' && t.text.includes('Built'))).toBe(true)
  })
})
