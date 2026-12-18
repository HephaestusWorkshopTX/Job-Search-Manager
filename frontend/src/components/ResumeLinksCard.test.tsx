import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import type { UserProfile } from '../types'
import { ResumeLinksCard } from './ResumeLinksCard'

const BASE_PROFILE: UserProfile = {
  id: 1,
  email: 'alex@example.com',
  target_locations: null,
  role_domains: null,
  excluded_keywords: null,
  company_size_pref: null,
  employment_types: null,
  notes: null,
  full_name: 'Alex Rivera',
  phone: null,
  linkedin_url: 'https://www.linkedin.com/in/alexrivera',
  portfolio_url: 'https://linktr.ee/alexrivera',
  salary_expectation: null,
  work_authorization: null,
  resume_filename: 'AlexRivera_Resume.docx',
  resume_uploaded_at: '2026-12-18T12:00:00Z',
  resume_fingerprint: 'abc123',
  resume_links: [
    {
      url: 'https://linktr.ee/alexrivera',
      label: 'Publications & Links',
      source: 'resume',
      enabled: true,
      status: 'done',
      title: 'Alex Rivera | Linktree',
      summary: '- Publication: Portable Diagnostics (JBS, 2024)',
      sublinks: [
        {
          url: 'https://pubmed.ncbi.nlm.nih.gov/99999999/',
          label: 'Portable Diagnostics',
          title: 'Portable Diagnostics',
          snippet: 'Multi-site clinical validation across 400 samples.',
          status: 'done',
        },
      ],
    },
  ],
  updated_at: '2026-12-18T12:00:00Z',
}

describe('ResumeLinksCard', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(api, 'scoreListings').mockResolvedValue({ scored: 0, total: 0 })
  })

  it('displays extracted links, toggles inclusion, and edits context notes', async () => {
    const toggledProfile: UserProfile = {
      ...BASE_PROFILE,
      resume_links: [{ ...BASE_PROFILE.resume_links![0], enabled: false }],
    }
    const editedProfile: UserProfile = {
      ...BASE_PROFILE,
      resume_links: [
        {
          ...BASE_PROFILE.resume_links![0],
          summary: 'Updated publication notes',
          user_edited: true,
        },
      ],
    }
    const updateSpy = vi
      .spyOn(api, 'updateProfileLink')
      .mockResolvedValueOnce(toggledProfile)
      .mockResolvedValueOnce(editedProfile)
    const onChange = vi.fn()

    render(<ResumeLinksCard profile={BASE_PROFILE} onProfileChange={onChange} />)

    expect(screen.getByText('Publications & Links')).toBeInTheDocument()
    expect(screen.getByText('1/1 feeding context')).toBeInTheDocument()
    expect(screen.getByText('1 item')).toBeInTheDocument()

    // Toggle context inclusion off
    const toggle = screen.getByRole('switch', { name: 'In context' })
    fireEvent.click(toggle)
    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith({
        url: 'https://linktr.ee/alexrivera',
        enabled: false,
      })
    })

    // Expand and edit context notes
    fireEvent.click(screen.getByRole('button', { name: 'View / edit' }))
    expect(screen.getByText('Portable Diagnostics')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Edit notes' }))
    fireEvent.change(screen.getByLabelText('Context summary for Publications & Links'), {
      target: { value: 'Updated publication notes' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save notes' }))

    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith({
        url: 'https://linktr.ee/alexrivera',
        summary: 'Updated publication notes',
      })
    })
  })

  it('scans the current resume for links and adds a manual link', async () => {
    const extractSpy = vi
      .spyOn(api, 'extractProfileLinks')
      .mockResolvedValue(BASE_PROFILE)
    const addSpy = vi.spyOn(api, 'addProfileLink').mockResolvedValue(BASE_PROFILE)
    const onChange = vi.fn()

    render(<ResumeLinksCard profile={BASE_PROFILE} onProfileChange={onChange} />)

    fireEvent.click(screen.getByRole('button', { name: 'Scan resume for links' }))
    await waitFor(() => {
      expect(extractSpy).toHaveBeenCalledWith(false)
    })

    fireEvent.change(screen.getByLabelText('Add link URL'), {
      target: { value: 'https://orcid.org/0000-0001-2345-6789' },
    })
    fireEvent.change(screen.getByLabelText('Add link label'), {
      target: { value: 'ORCID' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Add link' }))
    await waitFor(() => {
      expect(addSpy).toHaveBeenCalledWith(
        'https://orcid.org/0000-0001-2345-6789',
        'ORCID',
      )
    })
  })
})
