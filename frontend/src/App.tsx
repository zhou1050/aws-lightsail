import { lazy, Suspense, type ReactNode } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Spin } from 'antd'
import { useAuth } from './auth/AuthContext'
import AppLayout from './components/Layout'

const LoginPage = lazy(() => import('./pages/Login'))
const DashboardPage = lazy(() => import('./pages/Dashboard'))
const InstancesPage = lazy(() => import('./pages/Instances'))
const CreateInstancePage = lazy(() => import('./pages/CreateInstance'))
const InstanceDetailPage = lazy(() => import('./pages/InstanceDetail'))
const CredentialsPage = lazy(() => import('./pages/Credentials'))
const TrafficPage = lazy(() => import('./pages/Traffic'))
const UsersPage = lazy(() => import('./pages/Users'))
const IntegrationsPage = lazy(() => import('./pages/Integrations'))
const EntriesPage = lazy(() => import('./pages/Entries'))
const EntryLogsPage = lazy(() => import('./pages/EntryLogs'))
const LogsPage = lazy(() => import('./pages/Logs'))
const NodesPage = lazy(() => import('./pages/Nodes'))
const SniPage = lazy(() => import('./pages/Sni'))
const ExternalNodesPage = lazy(() => import('./pages/ExternalNodes'))
const ConsistencyPage = lazy(() => import('./pages/Consistency'))

function PrivateRoute({ children, adminOnly = false }: { children: ReactNode; adminOnly?: boolean }) {
  const { token, user, loading } = useAuth()
  if (loading) {
    return (
      <div style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Spin size="large" />
      </div>
    )
  }
  if (!token) return <Navigate to="/login" replace />
  if (adminOnly && !user?.is_admin) return <Navigate to="/" replace />
  return <>{children}</>
}

export default function App() {
  return (
    <BrowserRouter>
      <Suspense
        fallback={
          <div style={{ minHeight: '50vh', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <Spin size="large" />
          </div>
        }
      >
        <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          path="/"
          element={
            <PrivateRoute>
              <AppLayout />
            </PrivateRoute>
          }
        >
          <Route index element={<DashboardPage />} />
          <Route path="instances" element={<InstancesPage />} />
          <Route path="instances/:region/:name" element={<InstanceDetailPage />} />
          <Route path="create" element={<CreateInstancePage />} />
          <Route path="traffic" element={<TrafficPage />} />
          <Route path="credentials" element={<CredentialsPage />} />
          <Route path="entries" element={<EntriesPage />} />
          <Route path="entry-logs" element={<EntryLogsPage />} />
          <Route path="logs" element={<LogsPage />} />
          <Route path="consistency" element={<ConsistencyPage />} />
          <Route
            path="external"
            element={
              <PrivateRoute adminOnly>
                <ExternalNodesPage />
              </PrivateRoute>
            }
          />
          <Route
            path="sni"
            element={
              <PrivateRoute adminOnly>
                <SniPage />
              </PrivateRoute>
            }
          />
          <Route
            path="nodes"
            element={
              <PrivateRoute adminOnly>
                <NodesPage />
              </PrivateRoute>
            }
          />
          <Route
            path="integrations"
            element={
              <PrivateRoute adminOnly>
                <IntegrationsPage />
              </PrivateRoute>
            }
          />
          <Route
            path="users"
            element={
              <PrivateRoute adminOnly>
                <UsersPage />
              </PrivateRoute>
            }
          />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </BrowserRouter>
  )
}
