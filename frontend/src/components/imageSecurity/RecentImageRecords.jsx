import styles from '../../pages/ImageSecurity.module.css'

const dateFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' })

export default function RecentImageRecords({ items, label, empty, busy, onOpen }) {
  if (!items.length) return <p className={styles.recentEmpty}>{empty}</p>
  return (
    <ul className={styles.recentRecords} aria-label={label}>
      {items.map(({ id, title, detail, openedAt }) => (
        <li key={id}>
          <button type="button" disabled={busy} onClick={() => onOpen(id)}>
            <span className={styles.recentTitle}>{title || `${label} ${id.slice(0, 8)}`}</span>
            <span className={styles.recentMeta}>
              {detail && <span>{detail}</span>}
              <time dateTime={new Date(openedAt).toISOString()}>{dateFormat.format(openedAt)}</time>
            </span>
          </button>
        </li>
      ))}
    </ul>
  )
}
