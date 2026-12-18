import { useEffect, useState } from 'react'
import { api } from '../api'
import { ProfileCard } from '../components/ProfileCard'
import { ResumeCard } from '../components/ResumeCard'
import { ResumeLinksCard } from '../components/ResumeLinksCard'
import type { UserProfile } from '../types'

export function ProfileView() {
  const [profile, setProfile] = useState<UserProfile | null>(null)
  const [profileKey, setProfileKey] = useState(0)

  useEffect(() => {
    api
      .getProfile()
      .then(setProfile)
      .catch(() => setProfile(null))
  }, [])

  const handleProfileUpdated = (next: UserProfile) => {
    const urlsAutoFilled =
      next.linkedin_url !== profile?.linkedin_url ||
      next.portfolio_url !== profile?.portfolio_url
    setProfile(next)
    if (urlsAutoFilled) {
      setProfileKey((k) => k + 1)
    }
  }

  return (
    <div className="flex flex-col gap-4 p-6">
      <h2 className="text-lg font-semibold">Profile</h2>
      <ProfileCard key={profileKey} />
      <ResumeCard onUploaded={handleProfileUpdated} />
      <ResumeLinksCard profile={profile} onProfileChange={handleProfileUpdated} />
    </div>
  )
}
