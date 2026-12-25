import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import { GmailSettingsCard } from './GmailSettingsCard'

vi.mock('../api', () => ({
  api: {
    gmailStatus: vi.fn(),
    getGmailCredentials: vi.fn(),
    gmailAuthUrl: vi.fn(),
    gmailDisconnect: vi.fn(),
    saveGmailCredentials: vi.fn(),
  },
}))

describe('GmailSettingsCard starring access', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.gmailStatus).mockResolvedValue({
      configured: true,
      connected: true,
      email: 'user@example.com',
      last_sync_at: null,
      can_star: false,
    })
    vi.mocked(api.getGmailCredentials).mockResolvedValue({
      source: 'env',
      client_id: '',
      redirect_uri: '',
      secret_set: false,
    })
  })

  it('explains that reconnecting is required to enable Gmail starring', async () => {
    render(<GmailSettingsCard />)

    expect(
      await screen.findByRole('button', { name: /reconnect gmail to enable starring/i }),
    ).toBeInTheDocument()
  })
})
