import type { LucideIcon } from 'lucide-react'
import { ArrowDownRight, ArrowUpRight } from 'lucide-react'
import CountUp from '@/components/CountUp'

type MetricCardProps = {
  label: string
  value: string
  numericValue?: number | null
  decimals?: number
  prefix?: string
  suffix?: string
  delta?: string
  trend?: 'up' | 'down'
  note: string
  icon: LucideIcon
  tone: 'cyan' | 'green' | 'violet' | 'amber'
}

function MetricCard({
  label,
  value,
  numericValue,
  decimals = 0,
  prefix = '',
  suffix = '',
  delta,
  trend,
  note,
  icon: Icon,
  tone,
}: MetricCardProps) {
  const TrendIcon = trend === 'up' ? ArrowUpRight : ArrowDownRight
  const hasCountableNumber = typeof numericValue === 'number' && Number.isFinite(numericValue)

  return (
    <article className="metric-card">
      <div className="metric-card__top">
        <span className="metric-label">{label}</span>
        <span className={`metric-icon metric-icon--${tone}`}>
          <Icon size={17} strokeWidth={1.8} />
        </span>
      </div>
      <div className="metric-card__value-row">
        <span className="metric-value">
          {hasCountableNumber ? (
            <CountUp
              to={numericValue}
              from={0}
              decimals={decimals}
              separator=","
              duration={1.05}
              prefix={prefix}
              suffix={suffix}
            />
          ) : (
            value
          )}
        </span>
        {delta && trend && (
          <span className={`metric-delta metric-delta--${tone}`}>
            <TrendIcon size={13} />
            {delta}
          </span>
        )}
      </div>
      <p className="metric-note">{note}</p>
    </article>
  )
}

export default MetricCard
