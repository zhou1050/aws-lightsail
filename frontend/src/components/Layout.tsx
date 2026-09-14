import {
  CloudServerOutlined,
  DashboardOutlined,
  KeyOutlined,
  LogoutOutlined,
  PlusOutlined,
  TeamOutlined,
  LineChartOutlined,
  ApiOutlined,
  GlobalOutlined,
  FileSearchOutlined,
  DeploymentUnitOutlined,
  SafetyCertificateOutlined,
  LinkOutlined,
  AuditOutlined,
} from '@ant-design/icons'
import { Layout, Menu, Typography, theme } from 'antd'
import type { MenuProps } from 'antd'
import type { MenuItemGroupType } from 'antd/es/menu/interface'
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'

const { Header, Sider, Content } = Layout

export default function AppLayout() {
  const { user, logout } = useAuth()
  const location = useLocation()
  const navigate = useNavigate()
  const { token: themeToken } = theme.useToken()

  const selected = '/' + (location.pathname.split('/')[1] || '')

  const instanceGroup: MenuItemGroupType = {
    type: 'group',
    label: '实例管理',
    children: [
      { key: '/instances', icon: <CloudServerOutlined />, label: <Link to="/instances">实例列表</Link> },
      { key: '/create', icon: <PlusOutlined />, label: <Link to="/create">开通实例</Link> },
      { key: '/traffic', icon: <LineChartOutlined />, label: <Link to="/traffic">流量</Link> },
      { key: '/credentials', icon: <KeyOutlined />, label: <Link to="/credentials">AWS 凭证</Link> },
    ],
  }
  const entryGroup: MenuItemGroupType = {
    type: 'group',
    label: '入口与探活',
    children: [
      { key: '/entries', icon: <GlobalOutlined />, label: <Link to="/entries">入口池</Link> },
      { key: '/logs', icon: <FileSearchOutlined />, label: <Link to="/logs">操作日志</Link> },
      { key: '/entry-logs', icon: <FileSearchOutlined />, label: <Link to="/entry-logs">探活日志</Link> },
      { key: '/consistency', icon: <AuditOutlined />, label: <Link to="/consistency">配置一致性</Link> },
      ...(user?.is_admin
        ? [
            { key: '/external', icon: <LinkOutlined />, label: <Link to="/external">外部节点</Link> },
            { key: '/sni', icon: <SafetyCertificateOutlined />, label: <Link to="/sni">SNI 库</Link> },
          ]
        : []),
    ],
  }
  const adminGroup: MenuItemGroupType = {
    type: 'group',
    label: '系统管理',
    children: [
      { key: '/nodes', icon: <DeploymentUnitOutlined />, label: <Link to="/nodes">节点管理</Link> },
      { key: '/integrations', icon: <ApiOutlined />, label: <Link to="/integrations">面板联动</Link> },
      { key: '/users', icon: <TeamOutlined />, label: <Link to="/users">用户管理</Link> },
    ],
  }
  const items: MenuProps['items'] = [
    { key: '/', icon: <DashboardOutlined />, label: <Link to="/">总览</Link> },
    instanceGroup,
    entryGroup,
    ...(user?.is_admin ? [adminGroup] : []),
  ]

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider breakpoint="lg" collapsedWidth={64} theme="dark">
        <div style={{ color: '#fff', padding: '16px', fontWeight: 700, fontSize: 16 }}>
          Lightsail
        </div>
        <Menu theme="dark" mode="inline" selectedKeys={[selected === '/' ? '/' : selected]} items={items} />
      </Sider>
      <Layout>
        <Header
          style={{
            background: themeToken.colorBgContainer,
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            padding: '0 24px',
            borderBottom: `1px solid ${themeToken.colorBorderSecondary}`,
          }}
        >
          <Typography.Text type="secondary">AWS Lightsail 管理平台</Typography.Text>
          <div style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
            <Typography.Text>
              {user?.username}
              {user?.is_admin ? '（管理员）' : ''}
            </Typography.Text>
            <a
              onClick={() => {
                logout()
                navigate('/login')
              }}
            >
              <LogoutOutlined /> 退出
            </a>
          </div>
        </Header>
        <Content style={{ margin: 24 }}>
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  )
}
