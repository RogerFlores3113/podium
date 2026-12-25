// Turns the backend's OpenAPI document into TypeScript: one interface per schema, one entry per route.
// Reads the document from standard input. `npm run types` writes src/api/schema.ts.
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

const VERBS = ['get', 'post', 'put', 'patch', 'delete']
const named = ref => ref.split('/').at(-1)
const property = name => (/^[A-Za-z_$][\w$]*$/.test(name) ? name : JSON.stringify(name))
const comment = (text, indent = '') =>
  text ? `${indent}/** ${text.trim().replace(/\*\//g, '* /').split('\n').map(line => line.trim()).join(`\n${indent} * `)} */\n` : ''

/** The names of all schemas that can be reached from these. */
function reach(schemas, starts) {
  const found = new Set()
  const visit = value => {
    if (Array.isArray(value)) return value.forEach(visit)
    if (!value || typeof value !== 'object') return
    if (typeof value.$ref === 'string') {
      const name = named(value.$ref)
      if (!found.has(name)) {
        found.add(name)
        visit(schemas[name])
      }
    }
    Object.values(value).forEach(visit)
  }
  visit(starts)
  return found
}

export function generate(spec) {
  const schemas = spec.components?.schemas ?? {}
  const operations = Object.entries(spec.paths).flatMap(([path, verbs]) =>
    VERBS.filter(verb => verbs[verb]).map(verb => ({ route: `${verb.toUpperCase()} ${path.replace(/^\/api/, '')}`, ...verbs[verb] })),
  )
  // What Podium answers always has every field. In what is sent to it, a field with a default can be left out.
  const answered = reach(schemas, operations.map(operation => operation.responses))
  // Except where a route leaves out whatever is empty.
  const thin = reach(schemas, operations.filter(operation => operation['x-without-empty']).map(operation => operation.responses))

  const canBeEmpty = value => (value.anyOf ?? []).some(option => option.type === 'null')
  const fields = (schema, complete, indent, isThin = false) =>
    Object.entries(schema.properties ?? {}).map(([name, value]) => {
      const optional = complete ? isThin && canBeEmpty(value) : !(schema.required ?? []).includes(name)
      return `${comment(value.description, indent)}${indent}${property(name)}${optional ? '?' : ''}: ${type(value, complete, indent)}\n`
    })

  const type = (schema, complete, indent = '') => {
    if (schema.$ref) return named(schema.$ref)
    if (schema.const !== undefined) return JSON.stringify(schema.const)
    if (schema.enum) return schema.enum.map(value => JSON.stringify(value)).join(' | ')
    const options = schema.anyOf ?? schema.oneOf
    if (options) return [...new Set(options.map(option => type(option, complete, indent)))].join(' | ')
    if (schema.type === 'array') {
      const item = type(schema.items ?? {}, complete, indent)
      return /[ |]/.test(item) ? `(${item})[]` : `${item}[]`
    }
    if (schema.type === 'object' || schema.properties) {
      if (schema.properties) return `{\n${fields(schema, complete, indent + '  ').join('')}${indent}}`
      const values = schema.additionalProperties
      return `Record<string, ${values && typeof values === 'object' ? type(values, complete, indent) : 'unknown'}>`
    }
    if (schema.type === 'string') return schema.format === 'binary' ? 'Blob' : 'string'
    if (schema.type === 'integer' || schema.type === 'number') return 'number'
    return { boolean: 'boolean', null: 'null' }[schema.type] ?? 'unknown'
  }

  const declarations = Object.entries(schemas)
    .filter(([name]) => !/^(HTTP)?ValidationError$/.test(name) && !name.startsWith('Body_'))
    .map(([name, schema]) => {
      const complete = answered.has(name)
      const open = schema.additionalProperties ? '  [other: string]: unknown\n' : ''
      return schema.properties && !schema.anyOf
        ? `${comment(schema.description)}export interface ${name} {\n${fields(schema, complete, '  ', thin.has(name)).join('')}${open}}\n`
        : `${comment(schema.description)}export type ${name} = ${type(schema, complete)}\n`
    })

  const body = operation => {
    const content = operation.requestBody?.content ?? {}
    if (content['multipart/form-data']) return 'FormData'
    const { schema } = content['application/json'] ?? Object.values(content)[0] ?? {}
    if (!schema) return null
    // A change sends only some fields, also where the same shape is answered in full.
    const partial = operation.route.startsWith('PATCH') && schema.$ref && answered.has(named(schema.$ref))
    return partial ? `Partial<${named(schema.$ref)}>` : type(schema, false, '    ')
  }
  const answer = operation => {
    const [, response] = Object.entries(operation.responses).find(([status]) => status.startsWith('2')) ?? []
    const schema = response?.content?.['application/json']?.schema
    return schema && Object.keys(schema).length ? type(schema, true, '    ') : response?.content ? 'unknown' : 'void'
  }
  const routes = operations.map(operation => {
    const params = (operation.parameters ?? [])
      .filter(param => param.in !== 'header')
      .map(param => `${property(param.name)}${param.required ? '' : '?'}: ${type(param.schema, false, '    ')}`)
    const sent = body(operation)
    if (sent) params.push(`body: ${sent}`)
    const args = params.length ? `{ ${params.join('; ')} }` : 'object'
    return `${comment(operation.description, '  ')}  ${JSON.stringify(operation.route)}: { args: ${args}; answer: ${answer(operation)} }\n`
  })

  return [
    '// Made by `npm run types` from the backend. Do not edit.\n',
    ...declarations,
    `export interface Routes {\n${routes.join('')}}\n`,
  ].join('\n')
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.stdout.write(generate(JSON.parse(readFileSync(0, 'utf8'))))
}
