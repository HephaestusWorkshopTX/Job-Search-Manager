import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import type { JobListing } from '../types'
import { CoverLetterPanel } from './CoverLetterPanel'

const BASE_LISTING: JobListing = {
  id: 42,
  source: 'linkedin',
  external_id: 'ex-42',
  title: 'Clinical Project Manager',
  company: 'Sample Health',
  url: 'https://example.com/jobs/42',
  location: 'Denver, CO',
  description: 'Lead clinical development timelines and regulatory validation.',
  match_score: 88,
  match_breakdown: null,
  match_analysis: null,
  tailored_resume: null,
  cover_letter: {
    status: 'done',
    markdown: 'Dear Sample Health Hiring Team,\n\nOriginal draft paragraph.\n\nSincerely,\nAlex Rivera',
    previous_markdown: 'Dear Sample Health Hiring Team,\n\nEarlier draft paragraph.\n\nSincerely,\nAlex Rivera',
    draft_hash: 'aaa111',
    word_count: 11,
    references: ['Sample_CoverLetter.docx'],
    review: {
      status: 'done',
      draft_hash: 'aaa111',
      overall_score: 86,
      summary: 'Strong clinical focus with clear voice.',
      voice_match: 'Consistent with reference letters.',
      length_assessment: 'Fits comfortably on one page.',
      strengths: ['Direct opening'],
      covered_priorities: ['Clinical validation'],
      missed_priorities: ['Budget tracking'],
      cliches_or_flags: [],
      suggestions: [
        {
          target: 'Paragraph 2',
          issue: 'Add scope detail.',
          suggestion: 'Mention cross-functional team coordination.',
        },
      ],
    },
  },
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

describe('CoverLetterPanel', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(api, 'getProfile').mockResolvedValue(null)
  })

  it('edits draft inline and submits updated text via Save & Analyze', async () => {
    const updated: JobListing = { ...BASE_LISTING }
    const reviewSpy = vi.spyOn(api, 'reviewCoverLetter').mockResolvedValue(updated)
    const onUpdated = vi.fn()

    render(
      <CoverLetterPanel
        listing={BASE_LISTING}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={onUpdated}
        onError={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    const box = screen.getByLabelText('Edit cover letter draft')
    fireEvent.change(box, { target: { value: 'Dear Team,\n\nHand-edited copy.\n\nSincerely,\nAlex Rivera' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save & Analyze' }))

    await waitFor(() => {
      expect(reviewSpy).toHaveBeenCalledWith(
        42,
        'Dear Team,\n\nHand-edited copy.\n\nSincerely,\nAlex Rivera',
        true,
      )
    })
    expect(onUpdated).toHaveBeenCalledWith(updated)
  })

  it('renders review scorecard, feeds suggestion into revision notes, and reverts to prior draft', async () => {
    const revertSpy = vi.spyOn(api, 'updateListingCoverLetter').mockResolvedValue(BASE_LISTING)

    render(
      <CoverLetterPanel
        listing={BASE_LISTING}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={vi.fn()}
        onError={vi.fn()}
      />,
    )

    expect(screen.getByText('86/100')).toBeInTheDocument()
    // Drawer starts closed with summary visible and detailed edits hidden
    expect(screen.getByText('Strong clinical focus with clear voice.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Revision note' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Draft analysis/i }))
    fireEvent.click(screen.getByRole('button', { name: '+ Revision note' }))
    const notesBox = screen.getByLabelText('Revision instructions (optional)') as HTMLTextAreaElement
    expect(notesBox.value).toContain('Paragraph 2: Mention cross-functional team coordination.')

    fireEvent.click(screen.getByRole('button', { name: 'Revert to prior draft' }))
    await waitFor(() => {
      expect(revertSpy).toHaveBeenCalledWith(42, BASE_LISTING.cover_letter?.previous_markdown)
    })
  })

  it('pins a standing style rule and restores a draft snapshot from history', async () => {
    const addRuleSpy = vi
      .spyOn(api, 'addCoverLetterRule')
      .mockResolvedValue({ cover_letter_style_rules: ['Keep openings direct'] })
    const restoreSpy = vi
      .spyOn(api, 'restoreCoverLetterDraft')
      .mockResolvedValue(BASE_LISTING)

    const withHistory: JobListing = {
      ...BASE_LISTING,
      cover_letter: {
        ...BASE_LISTING.cover_letter!,
        history: [
          {
            id: 'snap-1',
            markdown: 'Earlier snapshot text',
            source: 'edited',
            word_count: 3,
            created_at: '2026-12-17T00:00:00Z',
          },
        ],
      },
    }

    render(
      <CoverLetterPanel
        listing={withHistory}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={vi.fn()}
        onError={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /Style rules/i }))
    fireEvent.change(screen.getByLabelText('New standing style rule'), {
      target: { value: 'Keep openings direct' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Pin rule' }))

    await waitFor(() => {
      expect(addRuleSpy).toHaveBeenCalledWith('Keep openings direct')
    })

    fireEvent.click(screen.getByRole('button', { name: 'Restore' }))
    await waitFor(() => {
      expect(restoreSpy).toHaveBeenCalledWith(42, 'snap-1')
    })
  })

  it('flags overstated claim via I didnt do this, saves to missing_skills, and revises draft', async () => {
    const addMissingSpy = vi
      .spyOn(api, 'addMissingSkill')
      .mockResolvedValue({ missing_skills: ['Budget tracking'] })
    const reviseSpy = vi
      .spyOn(api, 'reviseCoverLetter')
      .mockResolvedValue(BASE_LISTING)

    render(
      <CoverLetterPanel
        listing={BASE_LISTING}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={vi.fn()}
        onError={vi.fn()}
      />,
    )

    // Open the Draft analysis drawer, then click "I didn't do this" on missed priority ("Budget tracking")
    fireEvent.click(screen.getByRole('button', { name: /Draft analysis/i }))
    const flagButtons = screen.getAllByRole('button', { name: "I didn't do this" })
    // Button 0 is top toolbar, button 1 is covered_priorities, button 2 is missed_priorities ("Budget tracking")
    fireEvent.click(flagButtons[2])

    const input = screen.getByLabelText("Claim or skill I didn't do") as HTMLInputElement
    expect(input.value).toBe('Budget tracking')

    fireEvent.click(screen.getByRole('button', { name: 'Save & remove from draft' }))
    await waitFor(() => {
      expect(addMissingSpy).toHaveBeenCalledWith('Budget tracking')
      expect(reviseSpy).toHaveBeenCalledWith(
        42,
        expect.objectContaining({
          instructions: expect.stringContaining('Budget tracking'),
          use_review: false,
        }),
        true,
      )
    })
  })

  it('toggles Show changes inside Preview (defaulting to Full diff) and puts Copy all inside Raw .md', () => {
    render(
      <CoverLetterPanel
        listing={BASE_LISTING}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={vi.fn()}
        onError={vi.fn()}
      />,
    )

    expect(screen.queryByRole('button', { name: 'Copy .md' })).not.toBeInTheDocument()
    const changesSwitch = screen.getByRole('switch', { name: 'Show changes' })
    expect(changesSwitch).toHaveAttribute('aria-checked', 'false')

    fireEvent.click(changesSwitch)
    expect(changesSwitch).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText(/1 change/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Full diff/i })).toHaveAttribute(
      'aria-pressed',
      'true',
    )

    fireEvent.click(screen.getByRole('button', { name: 'Raw .md' }))
    expect(screen.getByRole('button', { name: 'Copy all' })).toBeInTheDocument()
  })

  it('starts with Show changes off, then turns it on when a fresh AI revision lands', () => {
    const { rerender } = render(
      <CoverLetterPanel
        listing={BASE_LISTING}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={vi.fn()}
        onError={vi.fn()}
      />,
    )

    expect(screen.getByRole('switch', { name: 'Show changes' })).toHaveAttribute(
      'aria-checked',
      'false',
    )

    const revised: JobListing = {
      ...BASE_LISTING,
      cover_letter: {
        ...BASE_LISTING.cover_letter!,
        markdown: 'Dear Sample Health Hiring Team,\n\nRevised draft paragraph.\n\nSincerely,\nAlex Rivera',
        revised_at: '2026-12-18T15:00:00Z',
      },
    }

    rerender(
      <CoverLetterPanel
        listing={revised}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={vi.fn()}
        onError={vi.fn()}
      />,
    )

    expect(screen.getByRole('switch', { name: 'Show changes' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    expect(screen.getByRole('button', { name: /Full diff/i })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('closes the Draft analysis drawer when a revision lands and re-opens on Re-analyze draft', async () => {
    const reviewSpy = vi.spyOn(api, 'reviewCoverLetter').mockResolvedValue(BASE_LISTING)

    const { rerender } = render(
      <CoverLetterPanel
        listing={BASE_LISTING}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={vi.fn()}
        onError={vi.fn()}
      />,
    )

    const drawerBtn = screen.getByRole('button', { name: /Draft analysis/i })
    expect(drawerBtn).toHaveAttribute('aria-expanded', 'false')

    // User opens the drawer to inspect suggestions
    fireEvent.click(drawerBtn)
    expect(drawerBtn).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('button', { name: '+ Revision note' })).toBeInTheDocument()

    // Revision arrives → drawer automatically closes so the fresh draft leads
    const revised: JobListing = {
      ...BASE_LISTING,
      cover_letter: {
        ...BASE_LISTING.cover_letter!,
        markdown: 'Dear Sample Health Hiring Team,\n\nPolished draft.\n\nSincerely,\nAlex Rivera',
        revised_at: '2026-12-18T15:06:00Z',
      },
    }
    rerender(
      <CoverLetterPanel
        listing={revised}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={vi.fn()}
        onError={vi.fn()}
      />,
    )

    expect(screen.getByRole('button', { name: /Draft analysis/i })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
    expect(screen.queryByRole('button', { name: '+ Revision note' })).not.toBeInTheDocument()

    // Clicking Re-analyze draft re-opens the drawer
    fireEvent.click(screen.getByRole('button', { name: 'Re-analyze draft' }))
    await waitFor(() => {
      expect(reviewSpy).toHaveBeenCalledWith(42, undefined, true)
    })
    expect(screen.getByRole('button', { name: /Draft analysis/i })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('unifies feedback into the Revise button and clears manual revision text after submitting', async () => {
    const reviseSpy = vi.spyOn(api, 'reviseCoverLetter').mockResolvedValue({
      ...BASE_LISTING,
      cover_letter: {
        ...BASE_LISTING.cover_letter!,
        markdown: 'Dear Sample Health Hiring Team,\n\nUpdated draft.\n\nSincerely,\nAlex Rivera',
        draft_hash: 'bbb222',
        revised_at: '2026-12-18T15:30:00Z',
      },
    })

    const { rerender } = render(
      <CoverLetterPanel
        listing={BASE_LISTING}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={vi.fn()}
        onError={vi.fn()}
      />,
    )

    // With fresh analysis, main button changes title and no duplicate card button exists
    const topRevise = screen.getByRole('button', { name: 'Revise with feedback' })
    fireEvent.click(screen.getByRole('button', { name: /Draft analysis/i }))
    expect(
      screen.queryByRole('button', { name: 'Revise using this feedback' }),
    ).not.toBeInTheDocument()

    // Open revise box, type instructions, submit → instructions should clear cleanly
    fireEvent.click(topRevise)
    const box = screen.getByLabelText('Revision instructions (optional)') as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: 'Tighten the opening sentence' } })
    const submitButtons = screen.getAllByRole('button', { name: 'Revise with feedback' })
    fireEvent.click(submitButtons[submitButtons.length - 1])

    await waitFor(() => {
      expect(reviseSpy).toHaveBeenCalledWith(
        42,
        expect.objectContaining({
          instructions: 'Tighten the opening sentence',
          use_review: true,
        }),
        true,
      )
    })

    // Re-open revise box after stale draft arrives → button says "Revise with AI" and textarea is empty
    const staleListing: JobListing = {
      ...BASE_LISTING,
      cover_letter: {
        ...BASE_LISTING.cover_letter!,
        draft_hash: 'bbb222',
        revised_at: '2026-12-18T15:30:00Z',
      },
    }
    rerender(
      <CoverLetterPanel
        listing={staleListing}
        docxAvailable
        coverStale={false}
        busy={false}
        elapsed={() => null}
        renderMarkdown={(t) => <p>{t}</p>}
        onListingUpdated={vi.fn()}
        onError={vi.fn()}
      />,
    )

    const aiReviseBtn = screen.getByRole('button', { name: 'Revise with AI' })
    fireEvent.click(aiReviseBtn)
    expect(
      (screen.getByLabelText('Revision instructions (optional)') as HTMLTextAreaElement).value,
    ).toBe('')
  })
})
