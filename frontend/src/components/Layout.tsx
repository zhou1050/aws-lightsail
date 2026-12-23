import {
  CloudServerOutlined,
  DashboardOutlined,
  KeyOutlined,
  LogoutOutlined,
  PlusOutlined,
  TeamOutlined,
  LineChartOutlined,
  ApiOutlined,
  FileSearchOutlined,
  SafetyCertificateOutlined,
  LinkOutlined,
  AuditOutlined,
  MenuOutlined,
} from '@ant-design/icons'
import { Button, Drawer, Grid, Layout, Menu, Typography, theme } from 'antd'
import type { MenuProps } from 'antd'
import type { MenuItemGroupType } from 'antd/es/menu/interface'
import { useState, type ReactNode } from 'react'
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'

const { Header, Sider, Content } = Layout

export default function AppLayout() {
  const { user, logout } = useAuth()
  const location = useLocation()
  const navigate = useNavigate()
  const { token: themeToken } = theme.useToken()
  const screens = Grid.useBreakpoint()
  const isMobile = !screens.md
  const [drawerOpen, setDrawerOpen] = useState(false)

  const selected = '/' + (location.pathname.split('/')[1] || '')

  const admin = Boolean(user?.is_admin)
  const link = (path: string, icon: ReactNode, label: string) => ({
    key: path,
    icon,
    label: <Link to={path}>{label}</Link>,
  })
  const group = (label: string, children: NonNullable<MenuItemGroupType['children']>): MenuItemGroupType[] => (
    children.length ? [{ type: 'group', label, children }] : []
  )

  // Grouped by business object; visibility per item matches the route guards in App.tsx.
  const items: MenuProps['items'] = [
    link('/', <DashboardOutlined />, '总览'),
    ...group('服务器', [
      link('/instances', <CloudServerOutlined />, '实例列表'),
      ...(admin && import.meta.env.VITE_CTYUN_ORIGIN ? [link('/ctyun', <CloudServerOutlined />, '天翼云开机'), link('/costs', <FileSearchOutlined />, '费用管理')] : []),
      link('/resources', <FileSearchOutlined />, 'AWS 资源盘点'),
      link('/create', <PlusOutlined />, '开通实例'),
      link('/traffic', <LineChartOutlined />, '流量监控'),
    ]),
    ...group('节点与伪装', admin ? [
      link('/panel-inventory', <LinkOutlined />, '面板节点档案'),
      link('/komari', <LinkOutlined />, '监控与线路质量'),
      link('/health-center', <LinkOutlined />, '健康与故障中心'),
      link('/tasks', <LinkOutlined />, '任务中心'),
      link('/migration-drills', <LinkOutlined />, '备用池与迁移演练'),
      link('/asset-batches', <LinkOutlined />, '批量资产编辑'),
      link('/assets', <LinkOutlined />, '资产与线路'),
      link('/servers', <LinkOutlined />, '服务器运维'),
      link('/external', <LinkOutlined />, '外部节点'),
      link('/sni', <SafetyCertificateOutlined />, 'SNI 库'),
    ] : []),
    ...group('自愈', [
      link('/consistency', <AuditOutlined />, '配置一致性'),
    ]),
    ...group('日志', [
      link('/logs', <FileSearchOutlined />, '操作日志'),
    ]),
    ...group('设置', [
      link('/credentials', <KeyOutlined />, 'AWS 凭证'),
      ...(admin ? [
        link('/integrations', <ApiOutlined />, '面板与集成'),
        link('/users', <TeamOutlined />, '用户管理'),
        link('/organization', <TeamOutlined />, 'AWS 组织子账户'),
      ] : []),
    ]),
  ]

  const menu = (
    <Menu
      theme="dark"
      mode="inline"
      inlineIndent={15}
      selectedKeys={[selected === '/' ? '/' : selected]}
      items={items}
      onClick={() => setDrawerOpen(false)}
    />
  )
  const brand = (
    <div style={{ color: '#fff', padding: '0 16px', lineHeight: '44px', fontWeight: 700, fontSize: 16 }}>
      NodeKeeper
    </div>
  )

  return (
    <Layout style={{ minHeight: '100vh' }}>
      {isMobile ? (
        <Drawer
          placement="left"
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          width={240}
          closable={false}
          styles={{ body: { padding: 0, background: '#001529' } }}
        >
          {brand}
          {menu}
        </Drawer>
      ) : (
        <Sider
          width={176}
          breakpoint="lg"
          collapsedWidth={64}
          theme="dark"
          style={{ position: 'sticky', top: 0, height: '100vh', overflow: 'auto' }}
        >
          {brand}
          {menu}
        </Sider>
      )}
      <Layout>
        <Header
          style={{
            background: themeToken.colorBgContainer,
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 12,
            padding: isMobile ? '0 12px' : '0 16px',
            borderBottom: `1px solid ${themeToken.colorBorderSecondary}`,
            position: isMobile ? 'sticky' : undefined,
            top: 0,
            zIndex: 10,
          }}
        >
          {isMobile ? (
            <Button type="text" icon={<MenuOutlined />} onClick={() => setDrawerOpen(true)}>
              菜单
            </Button>
          ) : (
            <Typography.Text type="secondary">NodeKeeper · 节点与实例控制台</Typography.Text>
          )}
          <div style={{ display: 'flex', gap: isMobile ? 8 : 16, alignItems: 'center', minWidth: 0 }}>
            <Typography.Text ellipsis style={{ maxWidth: isMobile ? 120 : undefined }}>
              {user?.username}
              {user?.is_admin && !isMobile ? '（管理员）' : ''}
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
        <Content className="nk-content" style={{ margin: isMobile ? 8 : 12, minWidth: 0 }}>
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  )
}
