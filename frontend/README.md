# Frontend — Job Search Manager

React 19 + TypeScript + Vite + Tailwind CSS 4 single-page app for Job Search Manager.

## Commands

```bash
npm install           # install dependencies
npm run dev           # dev server on :5173 (proxies /api → http://localhost:8000)
npm test              # run Vitest + React Testing Library suite
npm run test:watch    # Vitest watch mode
npm run lint          # run Oxlint
npm run build         # TypeScript check (tsc -b) + production Vite bundle to dist/
```

## Structure

- `src/api.ts` — typed `/api` fetch wrapper
- `src/types.ts` — shared API response & domain interfaces
- `src/hooks/` — data hooks (`useApplications`, `useResumeFingerprint`)
- `src/views/` — top-level tabs (`DashboardView`, `PipelineView`, `InboxView`, `JobsView`, `MaterialsView`, `ProfileView`, `SettingsView`)
- `src/components/` — focused UI panels, cards, badges, and forms
- `src/**/*.test.{ts,tsx}` — Vitest unit and component tests (`jsdom`)
