import { lazy, Suspense, type ReactNode } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Spin } from 'antd'
import { useAuth } from './auth/AuthContext'
import AppLayout from './components/Layout'

const LoginPage = lazy(() => import('./pages/Login'))
const DashboardPage = lazy(() => import('./pages/Dashboard'))
const OrganizationPage = lazy(() => import('./pages/Organization'))
const ResourcesPage = lazy(() => import('./pages/Resources'))
const Costs = lazy(() => import('./pages/WingReports'))
const CtyunPage = lazy(() => import('./pages/Ctyun'))
const InstancesPage = lazy(() => import('./pages/Instances'))
const CreateInstancePage = lazy(() => import('./pages/CreateInstance'))
const InstanceDetailPage = lazy(() => import('./pages/InstanceDetail'))
const CredentialsPage = lazy(() => import('./pages/Credentials'))
const TrafficPage = lazy(() => import('./pages/Traffic'))
const UsersPage = lazy(() => import('./pages/Users'))
const IntegrationsPage = lazy(() => import('./pages/Integrations'))
const LogsPage = lazy(() => import('./pages/Logs'))
const SniPage = lazy(() => import('./pages/Sni'))
const PanelInventoryPage = lazy(() => import('./pages/PanelInventory'))
const KomariPage = lazy(() => import('./pages/Komari'))
const TasksPage = lazy(() => import('./pages/Tasks'))
const HealthPage = lazy(() => import('./pages/HealthCenter'))
const MigrationDrills = lazy(() => import('./pages/MigrationDrills'))
const AssetBatches = lazy(() => import('./pages/AssetBatches'))
const AssetsPage = lazy(() => import('./pages/Assets'))
const ServerOpsPage = lazy(() => import('./pages/ServerOps'))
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
          <Route path="panel-inventory" element={<PrivateRoute adminOnly><PanelInventoryPage /></PrivateRoute>} />
          <Route path="komari" element={<PrivateRoute adminOnly><KomariPage /></PrivateRoute>} />
          <Route path="tasks" element={<PrivateRoute adminOnly><TasksPage /></PrivateRoute>} />
          <Route path="health-center" element={<PrivateRoute adminOnly><HealthPage /></PrivateRoute>} />
          <Route path="migration-drills" element={<PrivateRoute adminOnly><MigrationDrills /></PrivateRoute>} />
          <Route path="asset-batches" element={<PrivateRoute adminOnly><AssetBatches /></PrivateRoute>} />
          <Route path="assets" element={<PrivateRoute adminOnly><AssetsPage /></PrivateRoute>} />
          <Route path="servers" element={<PrivateRoute adminOnly><ServerOpsPage /></PrivateRoute>} />
          <Route path="costs" element={<PrivateRoute adminOnly><Costs /></PrivateRoute>} />
          <Route path="ctyun" element={<PrivateRoute adminOnly><CtyunPage /></PrivateRoute>} />
          <Route path="instances" element={<InstancesPage />} />
          <Route path="resources" element={<ResourcesPage />} />
          <Route path="instances/:region/:name" element={<InstanceDetailPage />} />
          <Route path="create" element={<CreateInstancePage />} />
          <Route path="traffic" element={<TrafficPage />} />
          <Route path="credentials" element={<CredentialsPage />} />
          <Route path="organization" element={<PrivateRoute adminOnly><OrganizationPage /></PrivateRoute>} />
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
