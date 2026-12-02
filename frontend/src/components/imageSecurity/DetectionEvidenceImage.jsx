import { useEffect, useState } from 'react'
import { LeftOutlined, PictureOutlined, RightOutlined } from '@ant-design/icons'
import { Button } from 'antd'
import { visibleEvidenceBoxes } from '../../utils/detectionEvidence'
import styles from '../../pages/ImageSecurity.module.css'
import ImagePreview from './ImagePreview'

function usePreviewUrl(file) {
  const [preview, setPreview] = useState(null)

  useEffect(() => {
    if (!file) return undefined
    const url = URL.createObjectURL(file)
    setPreview({ file, url })
    return () => URL.revokeObjectURL(url)
  }, [file])

  return preview && preview.file === file ? preview.url : null
}

export function PendingDetectionImage({ file }) {
  const src = usePreviewUrl(file)
  if (!file) return null
  return (
    <div className={styles.pendingImage}>
      {src && <img key={src} src={src} alt="" onError={(event) => { event.currentTarget.hidden = true }} />}
      <div className={styles.imageIdentity}>
        <span className={styles.muted}>待检测</span>
        <strong>{file.name}</strong>
      </div>
    </div>
  )
}

export default function DetectionEvidenceImage({
  file, run, size, evidence, onAttach, busy, activeBox, ocrRows, onBoxSelect, panelRef,
}) {
  const src = usePreviewUrl(file)
  const [loaded, setLoaded] = useState(null)
  const [failed, setFailed] = useState(null)
  const shape = loaded?.url === src ? size ?? loaded.size : null
  const boxes = visibleEvidenceBoxes(evidence.boxes, shape)
  const rowsByKey = new Map(ocrRows.map((row) => [row.key, row]))
  const locatedRows = boxes.map((box) => rowsByKey.get(box.join(','))).filter(Boolean)
  const activeIndex = Math.max(0, locatedRows.findIndex((row) => row.key === activeBox))
  const currentRow = locatedRows[activeIndex]
  const shownBoxes = boxes.slice(0, 128)
  const selectedBox = currentRow && boxes.find((box) => box.join(',') === currentRow.key)
  if (selectedBox && !shownBoxes.includes(selectedBox)) shownBoxes[shownBoxes.length - 1] = selectedBox
  const navigator = currentRow && (
    <div className={styles.evidenceNavigator} role="group" aria-label="OCR 证据浏览">
      <p aria-live="polite">{currentRow.text || '此区域无识别文字'}</p>
      {locatedRows.length > 1 && <div className={styles.evidenceSteps}>
        <Button type="text" size="small" icon={<LeftOutlined />} aria-label="上一处文字" title="上一处文字"
          onClick={() => onBoxSelect(locatedRows.at(activeIndex - 1).key)} />
        <span>{activeIndex + 1} / {locatedRows.length}</span>
        <Button type="text" size="small" icon={<RightOutlined />} aria-label="下一处文字" title="下一处文字"
          onClick={() => onBoxSelect(locatedRows[(activeIndex + 1) % locatedRows.length].key)} />
      </div>}
    </div>
  )

  function picture(expanded = false) {
    return (
      <div className={styles.imageArea}>
        <img src={src} alt="本次检测原图"
          onLoad={expanded ? undefined : (event) => setLoaded({
            url: src, size: [event.currentTarget.naturalWidth, event.currentTarget.naturalHeight],
          })}
          onError={expanded ? undefined : () => setFailed(src)} />
        {shownBoxes.map((box) => {
          const key = box.join(',')
          const position = {
            left: `${100 * box[0] / shape[0]}%`,
            top: `${100 * box[1] / shape[1]}%`,
            width: `${100 * (box[2] - box[0]) / shape[0]}%`,
            height: `${100 * (box[3] - box[1]) / shape[1]}%`,
          }
          const className = `${styles.selection} ${styles.evidenceBox}`
          return rowsByKey.has(key)
            ? <button type="button" key={key} className={className} style={position}
              aria-label={`OCR 文字框 ${boxes.indexOf(box) + 1}`} aria-pressed={currentRow?.key === key}
              onClick={() => onBoxSelect(key)} />
            : <span key={key} className={className} style={position} aria-hidden="true" />
        })}
      </div>
    )
  }

  return (
    <section ref={panelRef} tabIndex={-1} className={styles.analysisImage} aria-label="原图与定位证据">
      <div className={styles.surfaceHeading}>
        <h2>原图</h2>
        <div className={styles.imageActions}>
          {shape && (locatedRows.length < 2 || boxes.length > 128) && <span className={styles.imageMeta} aria-live="polite">
            {boxes.length
              ? `${evidence.label} ${boxes.length > 128 ? `${shownBoxes.length} / ${boxes.length}` : boxes.length}`
              : shape.join(' × ')}
          </span>}
          {src && failed !== src && <ImagePreview label="原图" controls={navigator}>{picture(true)}</ImagePreview>}
        </div>
      </div>
      {src && failed !== src ? (
        <>
          {navigator}
          <div className={`${styles.frame} ${styles.evidenceFrame}`}>{picture()}</div>
        </>
      ) : (
        <div className={`${styles.frame} ${styles.evidenceFrame}`}>
          <div className={styles.imageEmpty}>
            <PictureOutlined className={styles.emptyIcon} aria-hidden="true" />
            {src && <p role="status">无法预览此图片</p>}
            {!run && !src && <p>未选择图片</p>}
            {run && <label className={styles.field}>载入原图
              <input type="file" accept="image/*" disabled={busy}
                onChange={(event) => {
                  const selected = event.target.files[0]
                  event.target.value = ''
                  if (selected) onAttach(selected)
                }} />
            </label>}
          </div>
        </div>
      )}
    </section>
  )
}
