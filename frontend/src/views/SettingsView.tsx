import { BlockedSenders } from '../components/BlockedSenders'
import { GmailSettingsCard } from '../components/GmailSettingsCard'
import { LlmProviders } from '../components/LlmProviders'
import { SchedulerSettings } from '../components/SchedulerSettings'

export function SettingsView() {
  return (
    <div className="flex flex-col gap-4 p-6">
      <h2 className="text-lg font-semibold">Settings</h2>
      <GmailSettingsCard />
      <SchedulerSettings />
      <LlmProviders />
      <BlockedSenders />
    </div>
  )
}
