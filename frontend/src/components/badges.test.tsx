import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AttentionBadges, SourceBadge, StageBadge } from './badges'

describe('StageBadge', () => {
  it('renders the human-readable label for a stage', () => {
    render(<StageBadge stage="interview" />)
    expect(screen.getByText('Interview')).toBeInTheDocument()
  })

  it('renders the staffing active stage label', () => {
    render(<StageBadge stage="active" />)
    expect(screen.getByText('Active')).toBeInTheDocument()
  })
})

describe('SourceBadge', () => {
  it('maps known sources to display labels', () => {
    render(<SourceBadge source="linkedin-alert" />)
    expect(screen.getByText('LinkedIn alert')).toBeInTheDocument()
  })

  it('falls back to raw source string for unknown sources', () => {
    render(<SourceBadge source="referral" />)
    expect(screen.getByText('referral')).toBeInTheDocument()
  })

  it('applies subtle styling when requested', () => {
    render(<SourceBadge source="ats" subtle />)
    expect(screen.getByText('ATS').className).toContain('text-neutral-500')
  })
})


describe('AttentionBadges', () => {
  const baseProps = {
    attentionLevel: 'high' as const,
    attentionReasons: ['concrete_role_details' as const],
    gmailStarredAt: null,
  }

  it('renders nothing for normal-priority threads', () => {
    const { container } = render(
      <AttentionBadges {...baseProps} attentionLevel="normal" />,
    )

    expect(container).toBeEmptyDOMElement()
  })

  it('shows pending and unavailable star states when star state is requested', () => {
    const { rerender } = render(
      <AttentionBadges {...baseProps} gmailCanStar showStarState />,
    )
    expect(screen.getByText('Gmail star pending')).toBeInTheDocument()

    rerender(<AttentionBadges {...baseProps} gmailCanStar={false} showStarState />)
    expect(screen.getByText('Gmail star unavailable')).toBeInTheDocument()
  })

  it('hides pending star state outside the inbox but always shows a completed star', () => {
    const { rerender } = render(<AttentionBadges {...baseProps} />)
    expect(screen.getByText('High priority')).toBeInTheDocument()
    expect(screen.queryByText('Gmail star pending')).not.toBeInTheDocument()

    rerender(
      <AttentionBadges {...baseProps} gmailStarredAt="2026-12-01T00:00:00Z" />,
    )
    expect(screen.getByText('Starred in Gmail')).toBeInTheDocument()
  })
})
