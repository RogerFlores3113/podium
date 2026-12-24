/** In a file of its own, because tests have no server to load from. */
export const loadScript = (address: string): Promise<{ default?: unknown }> => import(/* @vite-ignore */ address)
