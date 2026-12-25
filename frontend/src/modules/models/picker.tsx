import { useState } from 'react'
import { call } from '../../api/client'
import { changed } from '../../api/data'
import { keyOf, nameOf, useOffers, type Offer } from '../../chat/models'
import type { Choice, Composer } from '../../core/module'
import { isOnById } from '../../core/registry'
import { navigate } from '../../core/router'
import { createOwn } from '../../core/me'
import { useStore } from '../../core/store'
import { toast } from '../../core/toasts'
import { Segments, Switch } from '../../ui/fields'
import { Icon } from '../../ui/icon'
import { ModelList } from './list'

const MOST = 4
const OLD_MS = 24 * 3600_000

/** Whether the list of the chat on the page is open. A shortcut opens it too. */
export const isPicking = createOwn(false)

/** Says which model answers, and opens the list of all of them. */
export function ModelButton({ composer }: { composer: Composer }) {
  const models = useStore(composer.state, now => now.models)
  const { offers, loading } = useOffers()
  const isLoading = useStore(composer.chat.state, now => now.phase === 'loading') || loading
  const isOpen = useStore(isPicking)
  const [anchor, setAnchor] = useState<HTMLButtonElement | null>(null)
  const first = models[0]
  const offer = first && offers.find(({ key }) => key === keyOf(first.model))
  const one = offer ? nameOf(offer.info) : (first?.model.model_id ?? (isLoading ? '' : 'Choose a model'))
  const name = models.length > 1 ? `${models.length} models` : one
  const effort = models.length === 1 && offer?.info.reasoning && first?.effort
  return (
    <>
      <button
        ref={setAnchor}
        type="button"
        className="pick"
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-label={name ? `Model: ${name}` : 'Model'}
        onClick={() => isPicking.set(!isOpen)}
      >
        <span className="cut">{name}</span>
        {effort && <span className="muted">{effortName(effort)}</span>}
        <Icon name="down" size={14} />
      </button>
      {isOpen && anchor && <Picker composer={composer} offers={offers} anchor={anchor} />}
    </>
  )
}

function Picker({ composer, offers, anchor }: { composer: Composer; offers: Offer[]; anchor: HTMLElement }) {
  const models = useStore(composer.state, now => now.models)
  const [isSeveral, setSeveral] = useState(models.length > 1)
  const single = models.length === 1 ? offers.find(offer => offer.key === keyOf(models[0]!.model)) : undefined
  const close = () => isPicking.set(false)

  const choose = ({ ref, key }: Offer) => {
    const kept = models.find(choice => keyOf(choice.model) === key)
    if (!isSeveral) {
      composer.choose([kept ?? { model: ref, effort: null }])
      close()
      return composer.focus()
    }
    const others = models.filter(choice => choice !== kept)
    if (!kept && models.length === MOST) return toast(`${MOST} models can answer at once. Take one away first.`)
    if (!kept) composer.choose([...models, { model: ref, effort: null }])
    else if (others.length) composer.choose(others)
  }
  const thinkingOf = ({ key }: Offer) => {
    const effort = isSeveral && models.find(choice => keyOf(choice.model) === key)?.effort
    return effort ? `Thinking: ${effortName(effort)}` : ''
  }

  return (
    <ModelList
      label="Choose a model"
      offers={offers}
      chosen={models.map(choice => keyOf(choice.model))}
      several={isSeveral}
      noteOf={thinkingOf}
      anchor={anchor}
      side="above"
      align="end"
      onChoose={choose}
      onClose={close}
    >
      <div className="models-end">
        {single?.info.reasoning && <Effort offer={single} choice={models[0]!} onChoose={choice => composer.choose([choice])} />}
        {isOnById('compare') && offers.length > 1 && (
          <div className="models-line">
            <span>Ask several models at once</span>
            <Switch
              label="Ask several models at once"
              on={isSeveral}
              onChange={on => {
                setSeveral(on)
                if (!on) composer.choose(models.slice(0, 1))
              }}
            />
          </div>
        )}
        <button
          type="button"
          className="menu-item"
          onClick={() => {
            close()
            navigate('/settings/models')
          }}
        >
          Manage models
        </button>
      </div>
    </ModelList>
  )
}

const effortName = (effort: string) => {
  if (effort === 'none') return 'Off'
  return effort === 'xhigh' ? 'Extra high' : effort.replace(/^./, letter => letter.toUpperCase())
}

/** How long the model thinks. Only there for models that let it be set. */
function Effort({ offer, choice, onChoose }: { offer: Offer; choice: Choice; onChoose(choice: Choice): void }) {
  const { efforts, default: usual, can_turn_off } = offer.info.reasoning!
  const options = [...(can_turn_off && !efforts.includes('none') ? ['none'] : []), ...efforts]
  if (!options.length) return null
  if (!usual) options.unshift('')
  return (
    <div className="models-line tall">
      <span>
        Thinking
        {usual && <span className="muted"> {effortName(usual)} unless you choose</span>}
      </span>
      <Segments
        label="Thinking"
        value={choice.effort ?? usual ?? ''}
        options={options.map(value => ({ value, name: value ? effortName(value) : 'As usual' }))}
        onChange={effort => onChoose({ ...choice, effort: effort === (usual ?? '') ? null : effort })}
      />
    </div>
  )
}

/** Models come and go. Those on this computer are looked up every time, the others once a day. */
export function lookForModels(offers: Offer[]): void {
  const connections = new Set(offers.map(offer => offer.connection))
  const old = [...connections].filter(({ local, models_at }) => local || !models_at || Date.now() - Date.parse(models_at) > OLD_MS)
  if (!old.length) return
  void Promise.allSettled(old.map(({ id }) => call('POST /connections/{connection_id}/refresh', { connection_id: id }))).then(() => changed('/connections'))
}
