import { useId, type CSSProperties } from 'react'
import './appearance.css'
import type { Theme } from '../../core/module'
import { useSlot } from '../../core/registry'
import { useUi } from '../../core/settings'
import { USUAL, useThemeChoice } from '../../core/theme'
import { Segments, Switch } from '../../ui/fields'
import { Page, Row, Rows, Section } from '../../ui/page'
import { SettingsParts } from '../settings/parts'
import type { SIZES, WIDTHS } from '.'

export function AppearancePage() {
  const themes = useSlot('theme')
  const [saved, choose] = useThemeChoice()
  const choice = { ...USUAL, ...saved }
  const [size, setSize] = useUi<keyof typeof SIZES>('text_size', 'normal')
  const [width, setWidth] = useUi<keyof typeof WIDTHS>('width', 'normal')
  const [light, dark] = [themes.filter(theme => !theme.dark), themes.filter(theme => theme.dark)]
  const follow = (follows: boolean) => {
    const isLight = light.some(({ id }) => id === choice.light)
    // Nothing changes at that moment: what is shown stays, on or off.
    choose(follows ? { ...choice, follows, light: isLight ? choice.light : USUAL.light } : { ...choice, follows, light: document.documentElement.dataset.theme ?? choice.light })
  }
  return (
    <Page title="Appearance">
      <Rows>
        <Row title="Follow the computer" note="One theme while it is set to light, another one while it is dark.">
          <Switch label="Follow the computer" on={choice.follows} onChange={follow} />
        </Row>
      </Rows>
      {choice.follows ? (
        <>
          <Themes title="Light" themes={light} value={choice.light} onChange={id => choose({ ...choice, light: id })} />
          <Themes title="Dark" themes={dark} value={choice.dark} onChange={id => choose({ ...choice, dark: id })} />
        </>
      ) : (
        <Themes title="Theme" themes={themes} value={choice.light} onChange={id => choose({ ...choice, light: id })} />
      )}
      <Section title="Messages">
        <Rows>
          <Row title="Text size">
            <Segments<keyof typeof SIZES>
              label="Text size"
              value={size}
              onChange={setSize}
              options={[
                { value: 'small', name: 'Small' },
                { value: 'normal', name: 'Normal' },
                { value: 'large', name: 'Large' },
                { value: 'larger', name: 'Larger' },
              ]}
            />
          </Row>
          <Row title="Width">
            <Segments<keyof typeof WIDTHS>
              label="Width"
              value={width}
              onChange={setWidth}
              options={[
                { value: 'normal', name: 'Normal' },
                { value: 'wide', name: 'Wide' },
              ]}
            />
          </Row>
          <SettingsParts of="appearance" />
        </Rows>
      </Section>
    </Page>
  )
}

function Themes({ title, themes, value, onChange }: { title: string; themes: Theme[]; value: string; onChange(id: string): void }) {
  const name = useId()
  return (
    <Section title={title}>
      <div className="themes" role="radiogroup" aria-label={title}>
        {themes.map(theme => (
          <label key={theme.id} className="theme">
            <input type="radio" name={name} className="unseen" checked={theme.id === value} onChange={() => onChange(theme.id)} />
            {/* A small window in the colours of the theme. */}
            <span className="theme-look" data-theme={theme.id} style={theme.tokens as CSSProperties} aria-hidden="true">
              <span className="theme-side" />
              <span className="theme-page">
                <i />
                <i />
                <b />
              </span>
            </span>
            {theme.name}
          </label>
        ))}
      </div>
    </Section>
  )
}
