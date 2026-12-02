import { useState } from 'react'
import styles from '../../pages/ImageSecurity.module.css'
import ImagePreview from './ImagePreview'

export default function InterventionImage({ label, src, size, box, onBox }) {
  const [drag, setDrag] = useState(null)
  const [failedSource, setFailedSource] = useState(null)
  const bounds = drag?.bounds ?? box
  const selectable = Boolean(onBox && size)
  const available = src && failedSource !== src
  const selection = selectable && bounds?.every(Number.isFinite) ? {
    left: `${100 * bounds[0] / size[0]}%`,
    top: `${100 * bounds[1] / size[1]}%`,
    width: `${100 * Math.max(0, bounds[2] - bounds[0]) / size[0]}%`,
    height: `${100 * Math.max(0, bounds[3] - bounds[1]) / size[1]}%`,
  } : null

  function point(event) {
    const rect = event.currentTarget.getBoundingClientRect()
    return [event.clientX - rect.left, event.clientY - rect.top].map((offset, index) => {
      const ratio = offset / [rect.width, rect.height][index]
      return Math.round(Math.max(0, Math.min(1, ratio)) * size[index])
    })
  }

  function move(event, finished = false) {
    if (!drag || event.pointerId !== drag.pointerId) return
    const [x, y] = point(event)
    const [startX, startY] = drag.start
    const next = [Math.min(x, startX), Math.min(y, startY), Math.max(x, startX), Math.max(y, startY)]
    if (finished) {
      if (next[0] < next[2] && next[1] < next[3]) onBox(next)
      setDrag(null)
    } else {
      setDrag({ ...drag, bounds: next })
    }
  }

  return (
    <figure className={styles.preview}>
      <figcaption className={styles.previewHeading}>
        <strong>{label}</strong>
        {available && <ImagePreview label={label}>
          <div className={styles.imageArea}>
            <img src={src} alt={label} />
            {selection && <span className={styles.selection} style={selection} aria-hidden="true" />}
          </div>
        </ImagePreview>}
      </figcaption>
      <div className={styles.frame}>
        {available ? (
          <div className={styles.imageArea}>
            <img src={src} alt={label} draggable={false} onError={() => setFailedSource(src)}
              className={selectable ? styles.selectable : undefined}
              onPointerDown={selectable ? (event) => {
                if (!event.isPrimary || event.button !== 0) return
                event.currentTarget.setPointerCapture(event.pointerId)
                setDrag({ pointerId: event.pointerId, start: point(event) })
              } : undefined}
              onPointerMove={selectable ? (event) => move(event) : undefined}
              onPointerUp={selectable ? (event) => move(event, true) : undefined}
              onLostPointerCapture={() => setDrag(null)} />
            {selection && <span className={styles.selection} style={selection} aria-hidden="true" />}
          </div>
        ) : <span className={styles.muted}>{src ? '图片加载失败' : '尚未生成'}</span>}
      </div>
    </figure>
  )
}
