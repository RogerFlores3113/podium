// @vitest-environment node
import { expect, test } from 'vitest'
import { generate } from './types.mjs'

const json = schema => ({ content: { 'application/json': { schema } } })
const ref = name => ({ $ref: `#/components/schemas/${name}` })
const document = {
  paths: {
    '/api/cats/{id}': {
      get: { parameters: [{ name: 'id', in: 'path', required: true, schema: { type: 'string' } }], responses: { 200: json(ref('Cat')) } },
      patch: { requestBody: json(ref('Cat')), responses: { 204: {} } },
    },
    '/api/cats': { post: { requestBody: json(ref('NewCat')), responses: { 201: json(ref('Cat')) } } },
  },
  components: {
    schemas: {
      Cat: { description: 'Purrs.', required: ['name'], properties: { name: { type: 'string' }, lives: { type: 'integer', default: 9 } } },
      NewCat: { required: ['name'], properties: { name: { type: 'string' }, lives: { type: 'integer', default: 9 }, mood: { anyOf: [{ enum: ['calm', 'wild'] }, { type: 'null' }] } } },
    },
  },
}

test('what the server answers has every field, what it is sent may leave out defaults', () => {
  const types = generate(document)
  expect(types).toContain('/** Purrs. */\nexport interface Cat {\n  name: string\n  lives: number\n}')
  expect(types).toContain('export interface NewCat {\n  name: string\n  lives?: number\n  mood?: "calm" | "wild" | null\n}')
})

test('where the server leaves out what is empty, such fields may be missing', () => {
  const thin = structuredClone(document)
  thin.components.schemas.Cat.properties.mood = { anyOf: [{ type: 'string' }, { type: 'null' }] }
  expect(generate(thin)).toContain('  mood: string | null\n')
  thin.paths['/api/cats/{id}'].get['x-without-empty'] = true
  expect(generate(thin)).toContain('  lives: number\n  mood?: string | null\n')
})

test('each route says what it takes and what it answers', () => {
  const types = generate(document)
  expect(types).toContain('"GET /cats/{id}": { args: { id: string }; answer: Cat }')
  expect(types).toContain('"PATCH /cats/{id}": { args: { body: Partial<Cat> }; answer: void }')
  expect(types).toContain('"POST /cats": { args: { body: NewCat }; answer: Cat }')
})

test('a route that takes a form or a file as it is says so', () => {
  const taking = (kind, schema) => ({ paths: { '/api/cats': { post: { requestBody: { content: { [kind]: { schema } } }, responses: { 204: {} } } } } })
  const file = { type: 'string', format: 'binary' }
  expect(generate(taking('audio/*', file))).toContain('"POST /cats": { args: { body: Blob }; answer: void }')
  expect(generate(taking('multipart/form-data', { properties: { file } }))).toContain('"POST /cats": { args: { body: FormData }; answer: void }')
})

test('a document without schemas gives an empty list of routes', () => {
  expect(generate({ paths: {} })).toContain('export interface Routes {\n}')
})
