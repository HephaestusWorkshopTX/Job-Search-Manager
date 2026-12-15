import { describe, expect, it } from 'vitest'
import { locationType } from './jobcard-utils'

describe('locationType', () => {
  it('classifies explicit remote locations', () => {
    expect(locationType('Remote - US')).toBe('remote')
    expect(locationType('Washington, DC (Remote)')).toBe('remote')
  })

  it('classifies work-from-home phrasing as remote', () => {
    // ADP requisitions use this verbatim without the word "remote".
    expect(locationType('Work from home, Virginia, United States')).toBe('remote')
    expect(locationType('Work-from-home, Texas')).toBe('remote')
  })

  it('classifies hybrid and onsite locations', () => {
    expect(locationType('Hybrid - Dallas, TX')).toBe('hybrid')
    expect(locationType('Ft. Worth, Texas, United States')).toBe('onsite')
  })

  it('returns null for missing location', () => {
    expect(locationType(null)).toBeNull()
    expect(locationType(undefined)).toBeNull()
    expect(locationType('')).toBeNull()
  })
})
