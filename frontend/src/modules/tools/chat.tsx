import { useEffect, useRef, useState } from 'react'
import type { Composer } from '../../core/module'
import { useSlot } from '../../core/registry'
import { navigate } from '../../core/router'
import { useStore } from '../../core/store'
import { IconButton } from '../../ui/button'
import { Switch } from '../../ui/fields'
import { Floating } from '../../ui/floating'
import { Row, Rows } from '../../ui/page'
import { aboutServer, useServers } from './servers'

const NAME = 'What this chat may use'

/** Opens the switches that count for this chat only. */
export function ToolsButton({ composer }: { composer: Composer }) {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null)
  return (
    <>
      <IconButton
        icon="tools"
        label={NAME}
        aria-haspopup="dialog"
        aria-expanded={anchor !== null}
        onClick={event => setAnchor(anchor ? null : event.currentTarget)}
      />
      {anchor && <Switches composer={composer} anchor={anchor} onClose={() => setAnchor(null)} />}
    </>
  )
}

function Switches({ composer, anchor, onClose }: { composer: Composer; anchor: HTMLElement; onClose(): void }) {
  const switches = useSlot('chatSwitch')
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => box.current?.querySelector('button')?.focus(), [])
  return (
    <Floating anchor={anchor} box={box} side="above" align="start" role="dialog" aria-label={NAME} className="chat-tools" onClose={onClose}>
      <Rows>
        {switches.map(one => (
          <one.view key={one.id} composer={composer} />
        ))}
      </Rows>
      <button
        type="button"
        className="menu-item"
        onClick={() => {
          onClose()
          navigate('/settings/tools')
        }}
      >
        Manage tools
      </button>
    </Floating>
  )
}

/** One switch for each server that is on at all. */
export function ServerSwitches({ composer }: { composer: Composer }) {
  const { data: servers = [] } = useServers()
  const off = useStore(composer.state, now => now.options.off)
  return servers
    .filter(({ enabled }) => enabled)
    .map(server => {
      const key = `mcp:${server.id}`
      return (
        <Row key={server.id} title={server.name} note={aboutServer(server)}>
          <Switch
            label={server.name}
            on={!off.includes(key)}
            onChange={on => composer.set({ off: on ? off.filter(one => one !== key) : [...off, key] })}
          />
        </Row>
      )
    })
}
