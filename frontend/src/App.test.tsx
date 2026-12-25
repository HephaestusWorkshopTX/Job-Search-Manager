import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { api } from './api'

vi.mock('./api', () => ({
  api: {
    listThreads: vi.fn(),
  },
}))

vi.mock('./hooks/useApplications', () => ({
  useApplications: () => ({
    applications: [],
    loading: false,
    error: null,
    refresh: vi.fn(),
    setStage: vi.fn(),
    remove: vi.fn(),
    create: vi.fn(),
  }),
}))

vi.mock('./views/DashboardView', () => ({
  DashboardView: () => <div>Dashboard mock</div>,
}))
vi.mock('./views/InboxView', () => ({
  InboxView: () => <div>Inbox mock</div>,
}))

describe('App', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.listThreads).mockResolvedValue([])
    history.replaceState(null, '', '#dashboard')
  })

  it('refreshes dashboard threads when returning from another tab', async () => {
    const user = userEvent.setup()
    render(<App />)

    await screen.findByText('Dashboard mock')
    const dashboardThreadCalls = () =>
      vi.mocked(api.listThreads).mock.calls.filter(([args]) => args === undefined)
        .length
    expect(dashboardThreadCalls()).toBe(1)

    await user.click(screen.getByRole('button', { name: 'Email' }))
    await screen.findByText('Inbox mock')
    await user.click(screen.getByRole('button', { name: 'Dashboard' }))

    await waitFor(() => expect(dashboardThreadCalls()).toBe(2))
  })
})
