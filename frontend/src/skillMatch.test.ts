import { describe, expect, it } from 'vitest'
import { matchingSkills, skillMatchesRequirement } from './skillMatch'

describe('skillMatchesRequirement', () => {
  it('matches identical phrases regardless of case/whitespace', () => {
    expect(skillMatchesRequirement('  AWS   Certification ', 'aws certification')).toBe(true)
  })

  it('matches a short skill inside a longer requirement', () => {
    expect(
      skillMatchesRequirement(
        'Experience with SQL, APIs, data pipelines, and cloud services (GCP/AWS)',
        'AWS',
      ),
    ).toBe(true)
  })

  it('matches when the saved phrase contains the requirement wording', () => {
    expect(skillMatchesRequirement('AWS', 'experience with AWS or GCP')).toBe(true)
  })

  it('does not match unrelated skills', () => {
    expect(skillMatchesRequirement('5+ years Python', 'Kubernetes')).toBe(false)
  })

  it('does not substring-match inside larger words', () => {
    // "R" stats language vs "React"/"Infrastructure" must not collide.
    expect(skillMatchesRequirement('React and infrastructure experience', 'R')).toBe(false)
    expect(skillMatchesRequirement('Terraform and AWS', 'R')).toBe(false)
  })

  it('requires 3+ chars for fuzzy matching', () => {
    expect(skillMatchesRequirement('Go microservices experience', 'Go')).toBe(false)
    expect(skillMatchesRequirement('Experience with Golang services', 'golang')).toBe(true)
  })

  it('handles edge punctuation on the saved phrase', () => {
    expect(skillMatchesRequirement('C++ systems work', '(C++)')).toBe(true)
  })
})

describe('matchingSkills', () => {
  it('returns every saved phrase that covers the requirement', () => {
    const skills = ['US citizenship', 'AWS', 'Kubernetes']
    expect(
      matchingSkills('Must be a US citizen with AWS experience', skills),
    ).toEqual(['US citizenship', 'AWS'])
  })

  it('returns empty when nothing covers the requirement', () => {
    expect(matchingSkills('PhD in genomics', ['AWS'])).toEqual([])
  })
})
