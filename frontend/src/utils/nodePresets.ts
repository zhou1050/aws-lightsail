import type { V2NodeNetwork, V2NodeProtocol } from '../api/client'

export interface NodePresetFields {
  port: number | string
  server_port: number
  protocol: V2NodeProtocol
  tls: 0 | 1 | 2
  network?: V2NodeNetwork
  listen_ip: string
  disable_sni: 0 | 1
  zero_rtt_handshake: 0 | 1
  rate: number
  flow?: string
  tls_settings?: string
  network_settings?: string
  encryption?: string
  encryption_settings?: string
  udp_relay_mode?: string
  congestion_control?: string
  cipher?: string
  up_mbps?: number | null
  down_mbps?: number | null
  obfs?: string
  obfs_password?: string
  padding_scheme?: string
  trusted_x_forwarded_for?: string[]
  tags?: string[]
  show?: 0 | 1
}

export interface NodePreset {
  key: string
  label: string
  description: string
  caveat: string
  autoDeployable: boolean
  fields: NodePresetFields
}

const clearedProtocolFields = {
  network: undefined,
  flow: '',
  tls_settings: '',
  network_settings: '',
  encryption: '',
  encryption_settings: '',
  udp_relay_mode: '',
  congestion_control: '',
  cipher: '',
  up_mbps: null,
  down_mbps: null,
  obfs: '',
  obfs_password: '',
  padding_scheme: '',
  trusted_x_forwarded_for: undefined,
}

const directDefaults = {
  port: 443,
  server_port: 443,
  listen_ip: '0.0.0.0',
  disable_sni: 0 as const,
  zero_rtt_handshake: 0 as const,
  rate: 1,
}

export const nodePresets: NodePreset[] = [
  {
    key: 'vless-xhttp-reality-auto',
    label: 'VLESS + XHTTP + REALITY（auto）',
    description: '推荐默认档，REALITY 直连并使用 XHTTP auto 模式，适合大多数新实例。',
    caveat: '保存为模板时不存 SNI，开通实例时从 SNI 库选择未占用的合格条目；直接建节点时也从 SNI 库勾选，程序不会生成伪装目标。',
    autoDeployable: true,
    fields: {
      ...clearedProtocolFields,
      ...directDefaults,
      protocol: 'vless',
      tls: 2,
      network: 'xhttp',
      network_settings: JSON.stringify({ mode: 'auto' }, null, 2),
      tags: ['template'],
      show: 0,
    },
  },
  {
    key: 'vless-xhttp-reality-packet-up',
    label: 'VLESS + XHTTP + REALITY（packet-up）',
    description: 'REALITY 直连的兼容性优先档，固定使用 XHTTP packet-up 模式。',
    caveat: '兼容性更稳但可能牺牲部分性能。保存为模板时不存 SNI，开通实例时从 SNI 库选择未占用的合格条目；直接建节点时也从 SNI 库勾选，程序不会生成伪装目标。',
    autoDeployable: true,
    fields: {
      ...clearedProtocolFields,
      ...directDefaults,
      protocol: 'vless',
      tls: 2,
      network: 'xhttp',
      network_settings: JSON.stringify({ mode: 'packet-up' }, null, 2),
      tags: ['template'],
      show: 0,
    },
  },
  {
    key: 'vless-tcp-reality-vision',
    label: 'VLESS + TCP + REALITY + Vision',
    description: 'REALITY 直连的性能优先档，使用 TCP 与 XTLS Vision。',
    caveat: '必须保留 Vision flow 和无头 TCP 配置。保存为模板时不存 SNI，开通实例时从 SNI 库选择未占用的合格条目；直接建节点时也从 SNI 库勾选，程序不会生成伪装目标。',
    autoDeployable: true,
    fields: {
      ...clearedProtocolFields,
      ...directDefaults,
      protocol: 'vless',
      tls: 2,
      network: 'tcp',
      flow: 'xtls-rprx-vision',
      network_settings: JSON.stringify({ header: { type: 'none' } }, null, 2),
      tags: ['template'],
      show: 0,
    },
  },
  {
    key: 'vless-xhttp-reality-mlkem',
    label: 'VLESS + XHTTP + REALITY + 后量子加密',
    description: '在 REALITY（auto）档基础上叠加 VLESS Encryption（mlkem768x25519plus），开通时只需选择 SNI。',
    caveat: '服务端私钥由面板生成，本程序不生成也不保存；mode=native、ticket=600s 取自 Xray 官方文档示例。客户端必须支持 VLESS Encryption，老客户端会连不上，使用前请先确认客户端版本。保存为模板时不存 SNI，开通实例时从 SNI 库选择未占用的合格条目；直接建节点时也从 SNI 库勾选，程序不会生成伪装目标。',
    autoDeployable: true,
    fields: {
      ...clearedProtocolFields,
      ...directDefaults,
      protocol: 'vless',
      tls: 2,
      network: 'xhttp',
      network_settings: JSON.stringify({ mode: 'auto' }, null, 2),
      encryption: 'mlkem768x25519plus',
      encryption_settings: JSON.stringify({ mode: 'native', ticket: '600s' }, null, 2),
      tags: ['template'],
      show: 0,
    },
  },
  {
    key: 'vless-xhttp-nginx-cover',
    label: 'VLESS + XHTTP + Nginx 掩护',
    description: '真实证书与本地 Nginx 掩护站前置档，适合需要更强入口防护的实例。',
    caveat: '必须使用实例专属 FQDN；默认 HTTP 证书模式，可按实际情况改为 DNS 模式并配置面板侧凭据。',
    autoDeployable: true,
    fields: {
      ...clearedProtocolFields,
      port: 443,
      server_port: 443,
      protocol: 'vless',
      tls: 1,
      network: 'xhttp',
      listen_ip: '127.0.0.1',
      disable_sni: 0,
      zero_rtt_handshake: 0,
      rate: 1,
      tls_settings: JSON.stringify({ cert_mode: 'http' }, null, 2),
      network_settings: JSON.stringify(
        {
          mode: 'packet-up',
          path: '/xhttp',
        },
        null,
        2,
      ),
      trusted_x_forwarded_for: ['X-V2Node-Proxy'],
      tags: ['template'],
      show: 0,
    },
  },
  {
    key: 'hysteria2-http-port-hopping',
    label: 'Hysteria2 + 真实证书 + 端口跳跃',
    description: '不开 obfs，流量形态接近标准 HTTP/3；客户端在 50000-53000 跳跃，服务端监听 UDP 443，开通时只需填写子域名。',
    caveat: '开机自动部署会下发持久化 UDP NAT，把 50000-53000 转发到 443；手工搭建需自行配置。真实证书依赖 Let’s Encrypt，同一域名频繁失败会被限流，请确保子域名已解析且 80 端口空闲。',
    autoDeployable: true,
    fields: {
      ...clearedProtocolFields,
      ...directDefaults,
      port: '50000-53000',
      server_port: 443,
      protocol: 'hysteria2',
      tls: 1,
      tls_settings: JSON.stringify({ cert_mode: 'http' }, null, 2),
      up_mbps: 0,
      down_mbps: 0,
      tags: ['template'],
      show: 0,
    },
  },
  {
    key: 'anytls-http',
    label: 'AnyTLS + 真实证书',
    description: '使用 HTTP-01 真实证书的 AnyTLS 直连档，避免自签证书被主动探测识破，开通时只需填写子域名。',
    caveat: '真实证书依赖 Let’s Encrypt，同一域名频繁失败会被限流，请确保子域名已解析且 80 端口空闲。',
    autoDeployable: true,
    fields: {
      ...clearedProtocolFields,
      ...directDefaults,
      protocol: 'anytls',
      tls: 1,
      network: 'tcp',
      tls_settings: JSON.stringify({ cert_mode: 'http' }, null, 2),
      tags: ['template'],
      show: 0,
    },
  },
  {
    key: 'shadowsocks-2022',
    label: 'Shadowsocks-2022',
    description: '适合需要轻量 Shadowsocks-2022 接入、且客户端支持 2022 系列密码套件的场景。',
    caveat: '无需 TLS 证书；自动部署会按模板的 server_port 检查 TCP 监听，请自行确认客户端兼容性。',
    autoDeployable: true,
    fields: {
      ...clearedProtocolFields,
      ...directDefaults,
      protocol: 'shadowsocks',
      tls: 0,
      network: 'tcp',
      cipher: '2022-blake3-aes-128-gcm',
      tags: [],
      show: 1,
    },
  },
  {
    key: 'hysteria2-standard',
    label: 'Hysteria2 常规',
    description: '适合高丢包或移动网络；请按实例带宽填写上行与下行 Mbps。',
    caveat: '⚠️ 自签证书隐蔽性弱：真实网站不会给出自签证书，主动探测一碰即露，建议仅自用测试。生产建议改用 http/dns 真实证书——把 host 改为域名后，NodeKeeper 开通实例时会自动建 DNS 记录并等待生效再签发。',
    autoDeployable: true,
    fields: {
      ...clearedProtocolFields,
      ...directDefaults,
      protocol: 'hysteria2',
      tls: 1,
      tls_settings: JSON.stringify({ cert_mode: 'self', allow_insecure: '1' }, null, 2),
      up_mbps: 0,
      down_mbps: 0,
      obfs: 'salamander',
      tags: [],
      show: 1,
    },
  },
  {
    key: 'anytls-standard',
    label: 'AnyTLS 常规',
    description: '使用 AnyTLS 的通用 TLS 直连档，适合支持该协议的客户端。',
    caveat: '⚠️ 默认 self 已设 allow_insecure="1"，但自签证书隐蔽性弱，建议仅自用测试。生产建议改用 http/dns 真实证书——把 host 改为域名后，NodeKeeper 会自动建 DNS 记录并等待生效再签发。',
    autoDeployable: true,
    fields: {
      ...clearedProtocolFields,
      ...directDefaults,
      protocol: 'anytls',
      tls: 1,
      network: 'tcp',
      tls_settings: JSON.stringify({ cert_mode: 'self', allow_insecure: '1' }, null, 2),
      tags: [],
      show: 1,
    },
  },
  {
    key: 'vless-ws-cdn',
    label: 'VLESS + WS + CDN',
    description: '适合由 Cloudflare 橙云代理隐藏源站；客户端 Host 必须填写已开启橙云的自有域名。',
    caveat: 'CDN 会增加链路延迟，且实例上仍需自行安装并配置对应服务端。',
    autoDeployable: false,
    fields: {
      ...clearedProtocolFields,
      ...directDefaults,
      protocol: 'vless',
      tls: 1,
      network: 'ws',
      tls_settings: JSON.stringify({ cert_mode: 'http' }, null, 2),
      network_settings: JSON.stringify({ path: '/', headers: {} }, null, 2),
      tags: [],
      show: 1,
    },
  },
]
