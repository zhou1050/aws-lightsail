export default function StatusDot({ color, label }: { color: string; label: string }) {
  const dotColor = {
    green: '#52c41a',
    red: '#ff4d4f',
    orange: '#faad14',
    processing: '#1677ff',
    default: '#8c8c8c',
  }[color] || color

  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      <span
        style={{
          width: 6,
          height: 6,
          borderRadius: '50%',
          background: dotColor,
          display: 'inline-block',
        }}
      />
      {label}
    </span>
  )
}
