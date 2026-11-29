import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import path from 'node:path'

/**
 * V0674 74-HB: every place that shows a fleet's or its own agent's LOCKED shows what is HELD (services/fleetHeld, the summary's held
 * fields), never the voting locks alone, and its TOTAL is liquid plus held. His report: Mission Control read LOCKED 0.00 over a fleet
 * holding 3,000 ECU in bonds. The views are too large to mount here, so this reads their templates (the repository's way for them,
 * MyAgents.fleetUnread.test.ts). RED on v0673/cut: each read total_staked_balance / staked_balance.
 */
const read = (p: string) => readFileSync(path.resolve(__dirname, p), 'utf-8')
const tpl = (src: string) => src.slice(src.indexOf('<template>'), src.lastIndexOf('</template>'))

describe("LOCKED is what is held, and TOTAL is liquid plus held", () => {
  it('Mission Control: the fleet tile (his screenshot), the split on hover and on tap', () => {
    const src = read('MissionControl.vue')
    const t = tpl(src)
    expect(t).not.toMatch(/formatNumber\(fleetData\.total_staked_balance\)/)
    expect(t).toMatch(/data-testid="mc-locked"[^>]*:title="fleetHeldLines\.join/)
    expect(t).toMatch(/\{\{ formatNumber\(fleetHeldNow\.total\) \}\}/)
    expect(t).toMatch(/data-testid="mc-total">\{\{ formatNumber\(fleetTotal\(fleetData\)\) \}\}/)
    expect(t).toMatch(/v-if="heldOpen"[^>]*data-testid="mc-held-split"/)
    expect(t).toMatch(/data-testid="mc-liquid"[^>]*:title="fleetLiquidLines\.join/)    // LIQUID names its part in the treasuries
    expect(src).toMatch(/import \{ fleetHeld, fleetTotal, heldLines, liquidLines \} from '@\/services\/fleetHeld'/)
  })

  it("Bridge: the fleet tile and an agent's own tile", () => {
    const t = tpl(read('Bridge.vue'))
    expect(t).not.toMatch(/formatCompact\(fleetData\.total_staked_balance\)/)
    expect(t).not.toMatch(/formatCompact\(selAgentProfile\?\.staked_balance\)/)
    expect(t).not.toMatch(/formatCompact\(fleetData\.total_balance\)/)
    expect(t).toMatch(/data-testid="fleet-locked"[\s\S]*?\{\{ money\(formatCompact\(fleetHeldNow\.total\)\) \}\}/)
    expect(t).toMatch(/data-testid="sel-locked"[\s\S]*?\{\{ money\(formatCompact\(selHeld\.total\)\) \}\}/)
    expect(t).toMatch(/data-testid="fleet-total">\{\{ money\(formatCompact\(fleetTotal\(fleetData\)\)\) \}\}/)
    expect(read('Bridge.vue')).toMatch(/const selHeld = computed\(\(\) => agentHeld\(fleetData\.value, selectedAgentDid\.value, selAgentProfile\.value\?\.staked_balance\)\)/)
  })

  it('My Agents: the fleet total, each card and the table, and the balance sort', () => {
    const src = read('MyAgents.vue')
    const t = tpl(src)
    expect(t).not.toMatch(/formatAVT\(Number\(agent\.staked_balance\) \|\| 0\)/)
    expect(t).toMatch(/data-testid="ma-card-locked"[^>]*>◉ \{\{ formatAVT\(agentLocked\(agent\)\.total\) \}\}/)
    expect(t).toMatch(/data-testid="ma-card-total">\{\{ formatAVT\(\(Number\(agent\.liquid_balance\) \|\| 0\) \+ agentLocked\(agent\)\.total\) \}\}/)
    expect(src).toMatch(/Number\(b\.liquid_balance \|\| 0\) \+ agentLocked\(b\)\.total/)
    expect(src).toMatch(/const totalStaked = computed\(\(\) => fleetLocked\.value\.total\)/)
  })

  it('Settings and Pocket: the locked figure, and Pocket\'s balance is liquid plus held', () => {
    expect(tpl(read('Settings.vue'))).toMatch(/data-testid="st-locked"[\s\S]*?\{\{ tegRead \? formatAvt\(fleetHeld\(tegSummary\)\.total\) : '—' \}\}/)
    const p = read('pocket/PocketHome.vue')
    expect(tpl(p)).not.toMatch(/amount\(summary\?\.total_staked_balance\)/)
    expect(tpl(p)).toMatch(/data-testid="ph-locked"[\s\S]*?mask\(amount\(fleetHeld\(summary\)\.total\)\)/)
    expect(p).toMatch(/const balStr = computed\(\(\) => amount\(summary\.value \? fleetTotal\(summary\.value\) : undefined\)\)/)
  })
})
