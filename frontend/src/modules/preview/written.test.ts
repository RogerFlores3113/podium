import { expect, test } from 'vitest'
import type { Message } from '../../api/types'
import { message } from '../../testing/chats'
import { fileNameOf, isLong, kindOf, titleOf, writtenIn } from './written'

const reply = (text: string, more: Partial<Message> = {}) => message('r', 'q', { parts: [{ type: 'text', text, step: 0 }], ...more })
const long = Array.from({ length: 16 }, (_, at) => `line ${at}`).join('\n')

test('pages, drawings and documents are told apart from code', () => {
  expect(kindOf({ language: 'html', text: '' })).toBe('page')
  expect(kindOf({ language: 'svg', text: '' })).toBe('drawing')
  expect(kindOf({ language: 'xml', text: '<?xml version="1.0"?>\n<svg viewBox="0 0 1 1">' })).toBe('drawing')
  expect(kindOf({ language: 'xml', text: '<note/>' })).toBe('code')
  expect(kindOf({ language: 'markdown', text: '' })).toBe('document')
  expect(kindOf({ language: 'toString', text: '' })).toBe('code')
})

test('a thing is called what it calls itself', () => {
  expect(titleOf({ language: 'html', text: '<title>Beds &amp; paths</title><script>alert(1)</script>' })).toBe('Beds & paths')
  expect(titleOf({ language: 'svg', text: '<svg><circle r="2"/></svg>' })).toBe('Drawing')
  expect(titleOf({ language: 'md', text: 'Intro\n\n## When to sow\n' })).toBe('When to sow')
  expect(titleOf({ language: 'python', text: 'x' })).toBe('python')
  expect(titleOf({ language: '', text: 'x' })).toBe('Code')
})

test('its file gets a name that every system takes', () => {
  expect(fileNameOf({ language: 'html', text: '<title>Beds: "north" / 2</title>' })).toBe('Beds-north-2.html')
  expect(fileNameOf({ language: 'html', text: '<title>***</title>' })).toBe('Page.html')
  expect(fileNameOf({ language: 'python', text: 'x' })).toBe('python.txt')
  expect(fileNameOf({ language: 'sql', text: 'x' })).toBe('sql.sql')
})

test('fifteen lines still fit into the chat', () => {
  expect(isLong({ language: '', text: long })).toBe(true)
  expect(isLong({ language: '', text: long.slice(long.indexOf('\n') + 1) })).toBe(false)
})

test('everything worth looking at is found, also in lists and quotes', () => {
  const text = `Here:\n\n\`\`\`html\n<p>1</p>\n\`\`\`\n\n- Or this:\n\n  ~~~HTML title=x\n  <p>2</p>\n  ~~~\n\n> \`\`\`svg\n> <svg/>\n> \`\`\`\n\n\`\`\`sh\nls\n\`\`\`\n\n\`\`\`js\n${long}\n\`\`\``
  expect(writtenIn(reply(text))).toEqual([
    { language: 'html', text: '<p>1</p>' },
    { language: 'html', text: '<p>2</p>' },
    { language: 'svg', text: '<svg/>' },
    { language: 'js', text: long },
  ])
})

test('a reply that is still being written has nothing to show yet', () => {
  expect(writtenIn(reply('```html\n<p>', { status: 'running' }))).toEqual([])
  expect(writtenIn(reply('No code at all.'))).toEqual([])
})

test('lines that end as Windows ends them, and noise, are no trouble', () => {
  expect(writtenIn(reply('```html\r\n<p>\r\n</p>\r\n```\r\n'))).toEqual([{ language: 'html', text: '<p>\n</p>' }])
  expect(writtenIn(reply(`${'> '.repeat(15_000)}\n\`\`\``))).toEqual([])
})
