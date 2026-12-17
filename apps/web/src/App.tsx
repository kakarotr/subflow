import { useState } from 'react'

import { AppHeader } from '@/components/app-header'
import { TasksWorkspace } from '@/features/tasks/tasks-workspace'

export type AppView =
  { kind: 'tasks' } | { kind: 'create' } | { kind: 'detail'; taskId: string; title: string }

export default function App() {
  const [appView, setAppView] = useState<AppView>({ kind: 'tasks' })

  return (
    <div className="flex min-h-screen flex-col">
      <AppHeader appView={appView} onBack={() => setAppView({ kind: 'tasks' })} />
      <main className="mx-auto w-full max-w-5xl px-4 pt-6 pb-24 sm:px-6 sm:pt-8">
        <TasksWorkspace appView={appView} onNavigate={setAppView} />
      </main>
    </div>
  )
}
