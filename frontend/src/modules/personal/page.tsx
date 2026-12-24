import { shown } from '../../core/keys'
import { changeSettings, useSettings, useUi } from '../../core/settings'
import { KeptField, Select, Switch } from '../../ui/fields'
import { Page, Row, Rows } from '../../ui/page'
import { SettingsParts } from '../settings/parts'

export function GeneralPage() {
  const { about, instructions, name_chats } = useSettings(settings => settings)
  const [enterSends, setEnterSends] = useUi('enter_sends', true)
  return (
    <Page title="General">
      <div className="form">
        <KeptField
          label="About you"
          lines={4}
          placeholder="What you do, what you know well, what you are working on"
          value={about}
          onSave={text => changeSettings({ about: text })}
        />
        <KeptField
          label="How models should answer"
          lines={4}
          placeholder="Short answers first, details when I ask. Metric units."
          hint="Goes along with every chat. A project can have instructions of its own."
          value={instructions}
          onSave={text => changeSettings({ instructions: text })}
        />
      </div>
      <Rows>
        <Row title="Enter sends the message" note={enterSends ? 'Shift and Enter start a new line.' : `Enter starts a new line, ${shown('mod+enter')} sends.`}>
          <Switch label="Enter sends the message" on={enterSends} onChange={setEnterSends} />
        </Row>
        <Row title="Name new chats">
          <Select<typeof name_chats>
            label="Name new chats"
            value={name_chats}
            options={[
              { value: 'model', name: 'With a short title' },
              { value: 'first_words', name: 'By their first words' },
            ]}
            onChange={value => void changeSettings({ name_chats: value })}
          />
        </Row>
        <SettingsParts of="general" />
      </Rows>
    </Page>
  )
}
