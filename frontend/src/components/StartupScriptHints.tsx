import { Button, Collapse, Typography, message } from 'antd'

const WAIT_FOR_DNS_SNIPPET = `# 等待域名解析到本机公网 IP 后再继续（HTTP-01 证书申请需要，最长约 15 分钟）
DOMAIN="example.com"
for i in $(seq 1 90); do
  MY_IP=$(curl -s --max-time 5 https://checkip.amazonaws.com | tr -d '[:space:]')
  [ -n "$MY_IP" ] && [ "$(getent ahostsv4 "$DOMAIN" | awk 'NR==1{print $1}')" = "$MY_IP" ] && break
  sleep 10
done`

export default function StartupScriptHints() {
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(WAIT_FOR_DNS_SNIPPET)
      message.success('已复制')
    } catch {
      message.warning('浏览器不允许自动复制，请手动选中复制')
    }
  }

  return (
    <Collapse
      size="small"
      style={{ marginBottom: 16 }}
      items={[
        {
          key: 'wait-dns',
          label: '示例：等待域名解析到本机 IP 再继续',
          children: (
            <>
              <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
                换机时先创建实例、再改域名解析，开机脚本可能先于解析生效运行。脚本里要申请证书（HTTP-01）时，
                把下面这段放在申请之前，把 DOMAIN 改成你的域名。
              </Typography.Paragraph>
              <pre style={{ margin: 0, whiteSpace: 'pre-wrap', fontSize: 12 }}>{WAIT_FOR_DNS_SNIPPET}</pre>
              <Button size="small" style={{ marginTop: 8 }} onClick={() => void copy()}>
                复制
              </Button>
            </>
          ),
        },
      ]}
    />
  )
}
