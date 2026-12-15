import type { ApplicationStage } from '../types'

export const STAGE_LABELS: Record<ApplicationStage, string> = {
  saved: 'Saved',
  applied: 'Applied',
  active: 'Active',
  screen: 'Screen',
  interview: 'Interview',
  offer: 'Offer',
  rejected: 'Rejected',
  withdrawn: 'Withdrawn',
}

export const STAGE_ORDER: ApplicationStage[] = [
  'saved',
  'applied',
  'screen',
  'interview',
  'offer',
  'rejected',
  'withdrawn',
]

// Staffing engagements don't "apply" — an engaged agency relationship is
// Active. Same board otherwise.
export const STAFFING_STAGE_ORDER: ApplicationStage[] = [
  'saved',
  'active',
  'screen',
  'interview',
  'offer',
  'rejected',
  'withdrawn',
]
