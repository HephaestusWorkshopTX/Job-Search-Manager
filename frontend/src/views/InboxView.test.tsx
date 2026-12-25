import { render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import type { Thread } from '../types'
import { InboxView } from './InboxView'

vi.mock('../api', () => ({
  api: {
    listThreads: vi.fn(),
    listApplications: vi.fn(),
    gmailStatus: vi.fn(),
    gmailAuthUrl: vi.fn(),
    gmailSyncNow: vi.fn(),
    updateThread: vi.fn(),
    createBlockedSender: vi.fn(),
    listMessages: vi.fn(),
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

const detailedOutreach = thread({
  id: 1,
  subject: 'Detailed contract opening',
  last_message_at: '2026-12-01T00:00:00Z',
  attention_level: 'high',
  attention_reasons: ['recruiter_identity', 'concrete_role_details', 'response_requested'],
  gmail_starred_at: '2026-12-01T00:01:00Z',
})

const vagueOutreach = thread({
  id: 2,
  subject: 'Vague check-in',
  last_message_at: '2026-12-02T00:00:00Z',
  attention_level: 'normal',
  attention_reasons: [],
  gmail_starred_at: null,
})

describe('InboxView priority outreach', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.listThreads).mockResolvedValue([vagueOutreach, detailedOutreach])
    vi.mocked(api.listApplications).mockResolvedValue([])
    vi.mocked(api.gmailStatus).mockResolvedValue({
      configured: true,
      connected: true,
      email: 'user@example.com',
      last_sync_at: null,
      can_star: true,
    })
  })

  it('pins high-priority recruiter outreach first and shows priority/star state', async () => {
    render(<InboxView />)

    expect(await screen.findByText('Detailed contract opening')).toBeInTheDocument()
    const rows = screen.getAllByRole('listitem')
    expect(rows[0]).toHaveTextContent('Detailed contract opening')
    expect(rows[1]).toHaveTextContent('Vague check-in')
    expect(within(rows[0]).getByText('High priority')).toBeInTheDocument()
    expect(within(rows[0]).getByText('Starred in Gmail')).toBeInTheDocument()
  })

  it('opens the outreach lane by default when priority outreach exists', async () => {
    vi.mocked(api.listThreads).mockResolvedValue([
      thread({
        id: 3,
        mail_kind: 'update',
        subject: 'Automated application update',
        counterpart: 'jobs@ats.example',
      }),
      vagueOutreach,
      detailedOutreach,
    ])

    render(<InboxView />)

    expect(await screen.findByText('Detailed contract opening')).toBeInTheDocument()
    expect(screen.queryByText('Automated application update')).not.toBeInTheDocument()
  })

  it('prompts for Gmail reauthorization when connected without starring access', async () => {
    vi.mocked(api.gmailStatus).mockResolvedValue({
      configured: true,
      connected: true,
      email: 'user@example.com',
      last_sync_at: null,
      can_star: false,
    })

    render(<InboxView />)

    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: /reconnect gmail to enable starring/i }),
      ).toBeInTheDocument()
    })
  })
})
