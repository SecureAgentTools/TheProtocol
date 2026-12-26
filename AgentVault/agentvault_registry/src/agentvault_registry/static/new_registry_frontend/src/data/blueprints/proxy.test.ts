// V0659 (e): the proxy line under a blueprint's legacy block links a recipe only where one is written, and its addresses
// are the public ones (the docs site's chapter 37, the recipes folder in the public repository).
import { describe, it, expect } from 'vitest'
import { RECIPES } from '@/services/proxy/spec'
import { BLUEPRINTS, PROXY_DOCS_URL, PROXY_RECIPES_URL, PROXY_RECIPE_IDS, proxyRecipeUrl, proxySecondRecipes, recipeBlueprintId } from './index'

describe('TheProtocol Proxy beside the blueprints', () => {
  it('names the nine blueprints with a written recipe, once each', () => {
    expect([...PROXY_RECIPE_IDS].sort()).toEqual(['bazaar', 'dynamo', 'foundry', 'hansa', 'keystone', 'lyceum', 'meridian', 'scrivener', 'trunk'])
    expect(new Set(PROXY_RECIPE_IDS).size).toBe(PROXY_RECIPE_IDS.length)
  })

  it('gives every recipe a blueprint that shows the legacy block the line sits in', () => {
    for (const id of PROXY_RECIPE_IDS) {
      const bp = BLUEPRINTS.find((b) => b.id === id)
      expect(bp, id).toBeDefined()
      expect(bp!.legacy?.length ?? 0, id).toBeGreaterThan(0)
    }
  })

  it("links a recipe by the blueprint's id, and none where no recipe is written", () => {
    expect(proxyRecipeUrl('hansa')).toBe(`${PROXY_RECIPES_URL}/hansa`)
    const without = BLUEPRINTS.filter((b) => !PROXY_RECIPE_IDS.includes(b.id))
    expect(without.length).toBeGreaterThan(0)
    for (const b of without) expect(proxyRecipeUrl(b.id), b.id).toBeNull()
  })

  it('V0683: every recipe the SDK ships names a blueprint with its line, and that line links the recipe\'s own folder', () => {
    // a recipe whose folder is not named for its blueprint (foundry_line, the FOUNDRY LINE blueprint) links both ways
    expect(recipeBlueprintId('foundry_line')).toBe('foundry')
    expect(proxyRecipeUrl('foundry')).toBe(`${PROXY_RECIPES_URL}/foundry_line`)
    const second = RECIPES.filter((r) => proxySecondRecipes(recipeBlueprintId(r.id)).some((x) => x.id === r.id))
    expect(second.map((r) => r.id)).toEqual(['press_cell'])
    expect(RECIPES.length - second.length).toBe(PROXY_RECIPE_IDS.length)
    for (const r of RECIPES.filter((x) => !second.includes(x))) {
      const bp = recipeBlueprintId(r.id)
      expect(BLUEPRINTS.find((b) => b.id === bp), r.id).toBeDefined()
      expect(proxyRecipeUrl(bp), r.id).toBe(`${PROXY_RECIPES_URL}/${r.id}`)
    }
  })

  it('87-OU: a second recipe of a blueprint (the press cell, over OPC UA) shows beside its first and names its own folder', () => {
    expect(recipeBlueprintId('press_cell')).toBe('foundry')
    expect(proxyRecipeUrl('foundry')).toBe(`${PROXY_RECIPES_URL}/foundry_line`)
    expect(proxySecondRecipes('foundry')).toEqual([{ id: 'press_cell', url: `${PROXY_RECIPES_URL}/press_cell` }])
    expect(proxySecondRecipes('hansa')).toEqual([])
    const bp = BLUEPRINTS.find((b) => b.id === 'foundry')!
    expect(bp.legacy?.some((l) => /OPC UA/.test(l.system))).toBe(true)
    expect(bp.nonClaims.some((c) => /beyond MQTT and OPC UA, such as ROS 2/.test(c))).toBe(true)
    expect(bp.nonClaims.some((c) => /OPC UA/.test(c) && /safety controller/.test(c))).toBe(true)
  })

  it('points at public https addresses', () => {
    expect(PROXY_DOCS_URL).toBe('https://docs.theprotocol.cloud/build/proxy')
    expect(PROXY_RECIPES_URL.startsWith('https://github.com/SecureAgentTools/TheProtocol/tree/main/theprotocol-sdk/proxy/recipes')).toBe(true)
  })
})
