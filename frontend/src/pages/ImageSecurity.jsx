import { useState } from 'react'
import { ArrowLeftOutlined, ScanOutlined } from '@ant-design/icons'
import { ConfigProvider, Tabs } from 'antd'
import DetectionTreePanel from '../components/imageSecurity/DetectionTreePanel'
import InterventionPanel from '../components/imageSecurity/InterventionPanel'
import styles from './ImageSecurity.module.css'

const theme = {
  token: { colorPrimary: '#176450', colorText: '#192826', colorBorder: '#dce5e0', borderRadius: 7 },
  components: {
    Button: { primaryShadow: 'none', defaultShadow: 'none' },
    Tree: { nodeSelectedBg: '#e5f1e9', nodeHoverBg: '#f1f6f2' },
  },
}

export default function ImageSecurity() {
  const [activeTab, setActiveTab] = useState('detection')
  const [handoff, setHandoff] = useState(null)

  function startIntervention(source) {
    setHandoff((current) => current?.runId === source.runId && current.file === source.file ? current : source)
    setActiveTab('interventions')
  }

  function clearHandoff(source) {
    setHandoff((current) => current === source ? null : current)
  }

  return (
    <main className={styles.shell}>
      <div className={styles.page}>
        <header className={styles.header}>
          <div className={styles.heading}>
            <span className={styles.headingIcon} aria-hidden="true"><ScanOutlined /></span>
            <h1>图像安全分析</h1>
          </div>
          <a href="/" className={styles.backLink}><ArrowLeftOutlined /> 返回聊天</a>
        </header>
        <ConfigProvider theme={theme}>
          <Tabs className={styles.tabs} activeKey={activeTab} onChange={setActiveTab} items={[
            { key: 'detection', label: '检测树', children: <DetectionTreePanel onHandoff={startIntervention} /> },
            { key: 'interventions', label: '干预验证',
              children: <InterventionPanel handoff={handoff} onClearHandoff={clearHandoff} /> },
          ]} />
        </ConfigProvider>
      </div>
    </main>
  )
}
