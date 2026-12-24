import type { app__api__mcp__ToolOut as ServerTool } from '../../api/schema'
import type { Server } from './servers'

/** A server that is a program, with nothing wrong, for tests. */
export function server(more: Partial<Server> = {}): Server {
  return {
    id: 's1',
    name: 'garden',
    title: 'Garden',
    command: 'npx',
    args: ['-y', 'garden-mcp'],
    cwd: null,
    env_names: [],
    to_confirm: 'print-1',
    url: null,
    header_names: [],
    enabled: true,
    state: 'ready',
    message: null,
    tools: [],
    protocol: '2025-11-25',
    version: '1.0',
    signed_in: false,
    ...more,
  }
}

export function tool(name: string, more: Partial<ServerTool> = {}): ServerTool {
  return { name, title: name, description: `Does ${name}.`, rule: 'ask', changed: false, read_only: false, ...more }
}
