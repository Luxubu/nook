import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider, useRouteError } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import '@fontsource/inter/400.css'
import '@fontsource/inter/500.css'
import '@fontsource/inter/600.css'
import '@fontsource/inter/700.css'
import '@fontsource/ibm-plex-mono/400.css'
import './index.css'
import Layout, { NotFound } from './components/Layout'
import { Page, Problem } from './components/ui'
import Home from './pages/Home'
import NewRepo from './pages/NewRepo'
import RepoLayout from './pages/Repo'
import { FilePage, TreePage } from './pages/Code'
import Edit from './pages/Edit'
import { CommitPage, CommitsPage } from './pages/Commits'
import { BranchesPage, ReviewPage } from './pages/Branches'
import { PipelinesPage, RunPage, RunsPage } from './pages/Runs'
import { AppsPage, RepoAppsPage } from './pages/Apps'
import LinksPage from './pages/Links'
import BackupPage from './pages/Backup'
import Settings from './pages/Settings'

const client = new QueryClient({
  defaultOptions: {
    // "always": Nook is on this Mac, so it works without the internet
    queries: { networkMode: 'always', retry: false, staleTime: 1000, gcTime: 30 * 60_000 },
  },
})
const Broken = () => <Page><Problem error={useRouteError()} /></Page>

const router = createBrowserRouter([{
  element: <Layout />,
  children: [{
    errorElement: <Broken />,
    children: [
      { path: '/', element: <Home /> },
      { path: '/new', element: <NewRepo /> },
      { path: '/runs', element: <RunsPage /> },
      { path: '/run/:id', element: <RunPage /> },
      { path: '/apps', element: <AppsPage /> },
      { path: '/apps/links', element: <LinksPage /> },
      { path: '/backup', element: <BackupPage /> },
      {
        path: '/r/:repo', element: <RepoLayout />, children: [
          { index: true, element: <TreePage /> },
          { path: 'file', element: <FilePage /> },
          { path: 'edit', element: <Edit /> },
          { path: 'commits', element: <CommitsPage /> },
          { path: 'commit/:sha', element: <CommitPage /> },
          { path: 'branches', element: <BranchesPage /> },
          { path: 'review', element: <ReviewPage /> },
          { path: 'pipelines', element: <PipelinesPage /> },
          { path: 'apps', element: <RepoAppsPage /> },
          { path: 'settings', element: <Settings /> },
        ],
      },
      { path: '*', element: <NotFound /> },
    ],
  }],
}])

createRoot(document.getElementById('root')!).render(<StrictMode><QueryClientProvider client={client}><RouterProvider router={router} /></QueryClientProvider></StrictMode>)
