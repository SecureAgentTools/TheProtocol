import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { mcpServerName } from './frameHost'

/**
 * V0681 80-F5 api-keys 4 (gwo_3abe8d3868ab42cb8dac77a9): the API keys page's MCP snippets named the server "theprotocol-prod" while their URL was
 * the sandbox's. The server is now named after the registry's own card name ("Sandbox Gallery" -> theprotocol-sandbox-gallery), and plain
 * "theprotocol" where the card names none. RED before: the function did not exist and the page printed theprotocol-prod on every frame.
 */
describe('the MCP server\'s name in a snippet', () => {
  it('follows the registry card\'s name', () => {
    expect(mcpServerName('Sandbox Gallery')).toBe('theprotocol-sandbox-gallery')
    expect(mcpServerName('EU')).toBe('theprotocol-eu')
    expect(mcpServerName('Rosa Regulator')).toBe('theprotocol-rosa-regulator')
  })
  it('never says the product twice, and is plain where nothing names the registry', () => {
    expect(mcpServerName('TheProtocol Registry')).toBe('theprotocol-registry')
    expect(mcpServerName('')).toBe('theprotocol')
    expect(mcpServerName(null)).toBe('theprotocol')
    expect(mcpServerName('  ***  ')).toBe('theprotocol')
  })
  it('is the name the API keys page prints, read from the card', () => {
    const src = fs.readFileSync(path.resolve(__dirname, '../views/ApiKeys.vue'), 'utf8')
    expect(src).not.toContain('theprotocol-prod')
    expect(src).toMatch(/mcpServerName\(\s*cardName\.value\s*\)/)
    expect(src).toMatch(/useOwnCardName\(\)/)
    const own = fs.readFileSync(path.resolve(__dirname, '../composables/useOwnCardName.ts'), 'utf8')
    expect(own).toMatch(/identity\?\.registry_name/)
  })
})
