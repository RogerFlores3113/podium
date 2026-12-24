import { useMemo, useState } from 'react'
import { useData } from '../../api/data'
import type { ModelTotals } from '../../api/schema'
import { dollars, many, short } from '../../core/format'
import { Segments } from '../../ui/fields'
import { Nothing, Page, Problem, Row, Rows } from '../../ui/page'

const SPANS = { today: 1, month: 30, all: 0 } // days, today among them
type Span = keyof typeof SPANS

export function UsagePage() {
  const [span, setSpan] = useState<Span>('month')
  const since = useMemo(() => (SPANS[span] ? daysAgo(SPANS[span] - 1) : undefined), [span])
  const { data, error, again } = useData('GET /usage', { since })
  const { data: connections } = useData('GET /connections')
  const local = new Set(connections?.filter(connection => connection.local).map(({ id }) => id))
  const cost = data?.reduce((sum, model) => sum + model.cost, 0) ?? 0
  const replies = data?.reduce((sum, model) => sum + model.replies, 0) ?? 0
  return (
    <Page
      title="Usage"
      action={
        <Segments<Span>
          label="Time"
          value={span}
          onChange={setSpan}
          options={[
            { value: 'today', name: 'Today' },
            { value: 'month', name: '30 days' },
            { value: 'all', name: 'All time' },
          ]}
        />
      }
    >
      {error && !data && <Problem error={error} again={again} />}
      {data?.length === 0 && <Nothing>No model was asked in this time.</Nothing>}
      {Boolean(data?.length) && (
        <>
          <p className="section-note">
            {many(replies, 'reply', 'replies')}
            {cost ? `, about ${dollars(cost)}. Podium counts with list prices, so the bill of a provider can differ.` : '.'}
          </p>
          <Rows label="Models">
            {data!.map(model => (
              <Row key={`${model.connection_id}/${model.model_id}`} item title={model.model} note={about(model)}>
                <span className={model.cost ? undefined : 'muted'}>{costOf(model, local.has(model.connection_id))}</span>
              </Row>
            ))}
          </Rows>
        </>
      )}
    </Page>
  )
}

const about = ({ connection, replies, input, output, cost, unpriced }: ModelTotals) =>
  [
    connection,
    many(replies, 'reply', 'replies'),
    `${short(input)} tokens read`,
    `${short(output)} written`,
    cost > 0 && unpriced > 0 && `${unpriced} without a known price`,
  ]
    .filter(Boolean)
    .join(' · ')

function costOf({ cost, unpriced }: ModelTotals, isLocal: boolean): string {
  if (cost) return dollars(cost)
  if (isLocal) return 'On your computer'
  return unpriced ? 'Price not known' : dollars(0)
}

/** As the server writes days, where the person is. */
export function daysAgo(days: number, now = new Date()): string {
  const day = new Date(now.getFullYear(), now.getMonth(), now.getDate() - days)
  return [day.getFullYear(), day.getMonth() + 1, day.getDate()].map(part => String(part).padStart(2, '0')).join('-')
}
