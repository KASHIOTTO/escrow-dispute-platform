import type { ReactNode } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import Layout from './components/Layout'
import { Spinner } from './components/ui'
import { useSession } from './lib/session'
import { CourtsPage, DisputePage, DisputesPage, JuryPage } from './pages/Disputes'
import { HomePage, SearchPage, ServicePage } from './pages/Browse'
import { InboxPage, NotificationsPage } from './pages/Inbox'
import { LoginPage, SettingsPage } from './pages/Account'
import { OrderPage, OrdersPage } from './pages/Orders'
import { DashboardPage, ListingEditorPage, MyListingsPage, ProfilePage, SavedPage } from './pages/Selling'

function Private({ children }: { children: ReactNode }) {
  const { user, ready } = useSession()
  const location = useLocation()
  if (!ready) return <Spinner />
  if (!user) return <Navigate to={`/login?next=${encodeURIComponent(location.pathname + location.search)}`} replace />
  return <>{children}</>
}

export default function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/search" element={<SearchPage />} />
        <Route path="/category/:category" element={<SearchPage />} />
        <Route path="/category/:category/:subcategory" element={<SearchPage />} />
        <Route path="/services/:id" element={<ServicePage />} />
        <Route path="/u/:handle" element={<ProfilePage />} />
        <Route path="/courts" element={<CourtsPage />} />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/settings" element={<Private><SettingsPage /></Private>} />
        <Route path="/orders" element={<Private><OrdersPage /></Private>} />
        <Route path="/orders/:id" element={<Private><OrderPage /></Private>} />
        <Route path="/inbox" element={<Private><InboxPage /></Private>} />
        <Route path="/inbox/:id" element={<Private><InboxPage /></Private>} />
        <Route path="/notifications" element={<Private><NotificationsPage /></Private>} />
        <Route path="/dashboard" element={<Private><DashboardPage /></Private>} />
        <Route path="/selling" element={<Private><MyListingsPage /></Private>} />
        <Route path="/selling/new" element={<Private><ListingEditorPage /></Private>} />
        <Route path="/selling/:id/edit" element={<Private><ListingEditorPage /></Private>} />
        <Route path="/saved" element={<Private><SavedPage /></Private>} />
        <Route path="/disputes" element={<Private><DisputesPage /></Private>} />
        <Route path="/disputes/:id" element={<Private><DisputePage /></Private>} />
        <Route path="/jury" element={<Private><JuryPage /></Private>} />
        <Route path="*" element={<div className="container narrow"><h1>Page not found</h1><p className="muted">That link does not lead anywhere.</p></div>} />
      </Routes>
    </Layout>
  )
}
