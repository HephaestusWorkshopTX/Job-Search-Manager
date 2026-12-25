import { render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import type { Thread } from '../types'
import { DashboardView } from './DashboardView'

vi.mock('../api', () => ({
  api: {
    listListings: vi.fn(),
  },
}))

function thread(overrides: Partial<Thread>): Thread {
  const base: Thread = {
    id: 1,
    source: 'other',
    mail_kind: 'outreach',
    risk_flags: null,
    subject: 'Outreach',
    counterpart: 'Alex Rivera <alex@staffing.example>',
    application_id: null,
    application_ids: [],
    snippet: 'Recruiter outreach',
    last_message_at: '2026-12-01T00:00:00Z',
    match_score: 4,
    needs_review: false,
    review_verdict: null,
    junk_reason: null,
    provider_thread_id: 'provider-thread-1',
    attention_level: 'normal',
    attention_reasons: null,
    gmail_starred_at: null,
  }
  return Object.assign(base, overrides)
}

const priorityThread = thread({
  id: 1,
  subject: 'Detailed contract opening',
  attention_level: 'high',
  attention_reasons: ['concrete_role_details'],
  gmail_starred_at: null,
})

const normalThread = thread({
  id: 2,
  subject: 'Application receipt',
  mail_kind: 'update',
  attention_level: 'normal',
  attention_reasons: [],
  gmail_starred_at: null,
})

describe('DashboardView priority outreach', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.listListings).mockResolvedValue([])
  })

  it('surfaces high-priority recruiter outreach above generic recent email', () => {
    render(
      <DashboardView
        applications={[]}
        threads={[normalThread, priorityThread]}
        loading={false}
        error={null}
      />,
    )

    const prioritySection = screen
      .getByRole('heading', { name: /priority recruiter outreach/i })
      .closest('div')
    expect(prioritySection).not.toBeNull()
    expect(within(prioritySection as HTMLElement).getByText('Detailed contract opening'))
      .toBeInTheDocument()
    expect(within(prioritySection as HTMLElement).getByText('High priority'))
      .toBeInTheDocument()
    expect(screen.getByText('priority recruiter emails')).toBeInTheDocument()
  })
})
