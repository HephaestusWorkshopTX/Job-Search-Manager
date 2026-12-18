import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import type { JobListing } from '../types'
import { ListingDetail } from './ListingDetail'

const LISTING_WITH_TAILORED_RESUME: JobListing = {
  id: 77,
  source: 'linkedin',
  external_id: 'ex-77',
  title: 'Clinical Project Manager',
  company: 'Sample Health',
  url: 'https://example.com/jobs/77',
  location: 'Remote (US)',
  description: 'Lead clinical software validation and project schedules.',
  match_score: 91,
  match_breakdown: null,
  match_analysis: null,
  tailored_resume: {
    status: 'done',
    markdown: '# Alex Rivera\n\nClinical Project Manager\n\n- Directed cross-functional validation teams.',
    generated_at: '2026-12-18T14:00:00Z',
  },
  cover_letter: null,
  salary_min: null,
  salary_max: null,
  salary_text: null,
  seniority: null,
  status: 'saved',
  tracked_org_id: null,
  already_in_pipeline: false,
  first_seen_at: '2026-12-01T00:00:00Z',
  last_seen_at: '2026-12-01T00:00:00Z',
}

describe('ListingDetail', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(api, 'getResume').mockResolvedValue({
      filename: 'AlexRivera_Resume.docx',
      text: 'Alex Rivera\n\nSystems Engineer\n\n- Led cross-functional engineering teams.',
      uploaded_at: '2026-12-01T00:00:00Z',
    })
    vi.spyOn(api, 'getProfile').mockResolvedValue(null)
  })

  it('keeps Show changes off by default on the Tailor resume tab and toggles Full diff on click', async () => {
    render(
      <ListingDetail
        listing={LISTING_WITH_TAILORED_RESUME}
        onClose={vi.fn()}
        onChanged={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole('tab', { name: /Tailor resume/i }))

    const changesSwitch = await screen.findByRole('switch', { name: 'Show changes' })
    expect(changesSwitch).toHaveAttribute('aria-checked', 'false')
    expect(screen.queryByRole('button', { name: /Full diff/i })).not.toBeInTheDocument()

    fireEvent.click(changesSwitch)
    await waitFor(() => {
      expect(changesSwitch).toHaveAttribute('aria-checked', 'true')
      expect(screen.getByRole('button', { name: /Full diff/i })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
    })
  })

  it('auto-enables Show changes right after a new tailored resume generation finishes', async () => {
    const reviewListing: JobListing = {
      ...LISTING_WITH_TAILORED_RESUME,
      tailored_resume: {
        status: 'review',
        generated_at: '2026-12-18T14:00:00Z',
        plan: {
          changes: [
            {
              id: 'c1',
              requirement: 'Clinical validation',
              action: 'reword',
              summary: 'Highlight validation leadership',
              detail: 'Emphasize clinical software validation leadership.',
            },
          ],
          structural: [],
        },
      },
    }
    const doneListing: JobListing = {
      ...LISTING_WITH_TAILORED_RESUME,
      tailored_resume: {
        status: 'done',
        markdown: '# Alex Rivera\n\nClinical Project Manager\n\n- Directed clinical software validation teams.',
        generated_at: '2026-12-18T15:10:00Z',
      },
    }
    vi.spyOn(api, 'applyListingResume').mockResolvedValue(doneListing)

    render(
      <ListingDetail
        listing={reviewListing}
        onClose={vi.fn()}
        onChanged={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole('tab', { name: /Tailor resume/i }))
    fireEvent.click(screen.getByRole('button', { name: /Apply 1 change/i }))

    const changesSwitch = await screen.findByRole('switch', { name: 'Show changes' })
    expect(changesSwitch).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('button', { name: /Full diff/i })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })
})
