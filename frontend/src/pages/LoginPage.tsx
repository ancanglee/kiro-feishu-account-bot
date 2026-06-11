import { useEffect, useState } from 'react'
import { Button, Card, Space, Typography } from 'antd'

const { Title, Paragraph } = Typography

export default function LoginPage() {
  const [wecom, setWecom] = useState(false)

  useEffect(() => {
    fetch('/api/auth/channels')
      .then((r) => r.json())
      .then((d) => setWecom(!!d.wecom))
      .catch(() => setWecom(false))
  }, [])

  return (
    <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '100vh', background: '#f0f2f5' }}>
      <Card style={{ width: 420, textAlign: 'center' }}>
        <Title level={3}>Kiro 账号管理平台</Title>
        <Paragraph type="secondary">使用企业 IM 账号登录，自助申请与管理 Kiro 账号</Paragraph>
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          <Button type="primary" size="large" block href="/api/auth/feishu/login">
            飞书登录
          </Button>
          {wecom && (
            <Button size="large" block href="/api/auth/wecom/login">
              企业微信登录
            </Button>
          )}
        </Space>
      </Card>
    </div>
  )
}
