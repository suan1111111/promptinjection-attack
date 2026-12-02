import { useState } from 'react'
import { ExpandOutlined } from '@ant-design/icons'
import { Button, Modal, Tooltip } from 'antd'
import styles from '../../pages/ImageSecurity.module.css'

export default function ImagePreview({ label, children, controls }) {
  const [open, setOpen] = useState(false)
  const action = `放大${label}`

  return (
    <>
      <Tooltip title={action}>
        <Button type="text" size="small" icon={<ExpandOutlined />} aria-label={action}
          onClick={() => setOpen(true)} />
      </Tooltip>
      <Modal centered open={open} title={label} footer={null} onCancel={() => setOpen(false)}
        width="min(1120px, calc(100vw - 28px))" rootClassName={styles.imageOverlay} destroyOnHidden>
        <div className={styles.previewCanvas} data-has-controls={controls ? 'true' : undefined}>{children}</div>
        {controls}
      </Modal>
    </>
  )
}
