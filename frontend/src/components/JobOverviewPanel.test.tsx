import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { JobListing } from '../types'
import { JobOverviewPanel } from './JobOverviewPanel'

const LONG_DESCRIPTION = Array.from(
  { length: 8 },
  (_, i) => `Line ${i + 1}: Manage cross-functional clinical software validation deliverables and risk registers.`,
).join('\n')

const SAMPLE_LISTING: JobListing = {
  id: 77,
  source: 'linkedin',
  external_id: 'ov-77',
  title: 'Clinical Project Manager',
  company: 'Sample Health',
  url: 'https://example.com/jobs/77',
  location: 'Denver, CO',
  description: LONG_DESCRIPTION,
  match_score: 91,
  match_breakdown: null,
  match_analysis: { status: 'done', fit_score: 88, requirements: [] },
  tailored_resume: { status: 'done', markdown: '# Alex Rivera', page_count: 2 },
  cover_letter: null,
  salary_min: 110000,
  salary_max: 135000,
  salary_text: '$110k–$135k',
  seniority: 'Mid-Senior',
  status: 'saved',
  tracked_org_id: null,
  already_in_pipeline: false,
  first_seen_at: '2026-12-01T00:00:00Z',
  last_seen_at: '2026-12-01T00:00:00Z',
}

describe('JobOverviewPanel', () => {
  it('renders completed steps in green and navigates when clicked', () => {
    const onSelectTab = vi.fn()
    render(
      <JobOverviewPanel
        listing={SAMPLE_LISTING}
        scorePanel={<div>Score panel</div>}
        onSelectTab={onSelectTab}
      />,
    )

    const reportBtn = screen.getByRole('button', { name: /Skill match report/i })
    const resumeBtn = screen.getByRole('button', { name: /Tailored resume/i })
    const coverBtn = screen.getByRole('button', { name: /Cover letter/i })

    expect(reportBtn.className).toContain('emerald')
    expect(resumeBtn.className).toContain('emerald')
    expect(coverBtn.className).not.toContain('emerald')

    fireEvent.click(coverBtn)
    expect(onSelectTab).toHaveBeenCalledWith('cover')
  })

  it('collapses long job descriptions and expands on click', () => {
    render(
      <JobOverviewPanel
        listing={SAMPLE_LISTING}
        scorePanel={null}
        onSelectTab={vi.fn()}
      />,
    )

    const expandBtn = screen.getByRole('button', { name: 'Expand description' })
    expect(expandBtn).toHaveAttribute('aria-expanded', 'false')

    fireEvent.click(expandBtn)
    expect(screen.getByRole('button', { name: 'Show less' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })
})
