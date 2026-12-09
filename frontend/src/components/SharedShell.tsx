import { useState } from 'react'
import type { ReactNode } from 'react'

export interface NavigationItemView {
  icon: string
  label: string
  page?: 'overview' | 'comparison' | 'benchmarks' | 'settings' | 'virtual-fog' | 'ifogsim2' | 'experiment-studio'
  target?: string
  engine?: 'python' | 'ifogsim2'
  view?: 'overview' | 'experiments' | 'results' | 'comparisons' | 'benchmarks' | 'history' | 'reproducibility'
}

export interface NavigationGroupView {
  label: string
  items: NavigationItemView[]
  engine?: 'python' | 'ifogsim2' | 'real-world'
}

export function ProductNavigation({
  groups,
  activeLabel,
  onNavigate,
}: {
  groups: NavigationGroupView[]
  activeLabel: string
  onNavigate: (item: NavigationItemView) => void
}) {
  const activeGroup = groups.find((group) => group.items.some((item) => item.label === activeLabel))
  const [expandedGroup, setExpandedGroup] = useState<string | null>(null)
  const openGroup = expandedGroup && groups.some((group) => group.label === expandedGroup)
    ? expandedGroup
    : activeGroup?.label ?? groups[0]?.label
  return (
    <nav className="product-navigation" aria-label="Product navigation">
      {groups.map((group) => (
        <details
          className="navigation-group"
          open={openGroup === group.label}
          onToggle={(event) => {
            if (event.currentTarget.open) setExpandedGroup(group.label)
            else if (expandedGroup === group.label) setExpandedGroup(null)
          }}
          key={group.label}
        >
          <summary className="navigation-group-title">
            {group.engine && <span className={`navigation-engine navigation-engine--${group.engine}`} />}
            <span>{group.label}</span>
          </summary>
          <div className="navigation-group-items">
            {group.items.map((item) => (
              <button
                type="button"
                className={`navigation-link${activeLabel === item.label ? ' navigation-link--active' : ''}`}
                key={`${group.label}-${item.label}`}
                aria-current={activeLabel === item.label ? 'page' : undefined}
                onClick={() => {
                  setExpandedGroup(group.label)
                  onNavigate(item)
                }}
              >
                <span className="material-symbols-outlined" aria-hidden="true">{item.icon}</span>
                <span>{item.label}</span>
              </button>
            ))}
          </div>
        </details>
      ))}
    </nav>
  )
}

export function PageBreadcrumb({
  section,
  page,
}: {
  section: string
  page: string
}) {
  return (
    <div className="page-breadcrumb" aria-label="Breadcrumb">
      <span>{section}</span>
      <span aria-hidden="true">/</span>
      <strong>{page}</strong>
    </div>
  )
}

export function StatusBadge({
  tone = 'neutral',
  children,
}: {
  tone?: 'neutral' | 'success' | 'warning' | 'danger' | 'info'
  children: ReactNode
}) {
  return <span className={`shared-status shared-status--${tone}`}>{children}</span>
}

export function MetricCard({
  label,
  value,
  detail,
  tone = 'neutral',
}: {
  label: string
  value: ReactNode
  detail?: ReactNode
  tone?: 'neutral' | 'success' | 'warning' | 'danger' | 'info'
}) {
  return (
    <article className="shared-metric-card">
      <div className="shared-metric-card-label">{label}</div>
      <div className={`shared-metric-card-value shared-metric-card-value--${tone}`}>{value}</div>
      {detail && <div className="shared-metric-card-detail">{detail}</div>}
    </article>
  )
}

export function LoadingState({
  label = 'Loading',
}: {
  label?: string
}) {
  return (
    <div className="shared-state shared-state--loading" role="status">
      <span className="shared-state-spinner" aria-hidden="true" />
      <span>{label}</span>
    </div>
  )
}

export function EmptyState({
  icon = 'inbox',
  title,
  description,
}: {
  icon?: string
  title: string
  description: string
}) {
  return (
    <div className="shared-state shared-state--empty">
      <span className="material-symbols-outlined" aria-hidden="true">{icon}</span>
      <strong>{title}</strong>
      <p>{description}</p>
    </div>
  )
}

export function ErrorState({
  title = 'Unable to complete this request',
  message,
}: {
  title?: string
  message: string
}) {
  return (
    <div className="shared-state shared-state--error" role="alert">
      <span className="material-symbols-outlined" aria-hidden="true">error</span>
      <strong>{title}</strong>
      <p>{message}</p>
    </div>
  )
}
