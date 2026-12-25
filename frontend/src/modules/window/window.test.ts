import { readFileSync } from 'node:fs'
import { expect, test } from 'vitest'
import { windowModule } from '.'

test('every theme in the stylesheet can be chosen, and every choice has its colours', () => {
  const blocks = readFileSync('src/ui/themes.css', 'utf8').matchAll(/\[data-theme='([\w-]+)'\] \{\s+color-scheme: (\w+)/g)
  const styled = [...blocks].map(([, id, scheme]) => ({ id, dark: scheme === 'dark' }))
  expect(windowModule.fills.theme!.map(({ id, dark }) => ({ id, dark }))).toEqual(styled)
})
