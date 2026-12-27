// V0689 89-CP: the contract's own page stands off the edge of the screen, and the line beside the list is in the desk's face.
import { describe, expect, it } from 'vitest'
import page from '@/views/GuildContractPage.vue?raw'
import desk from './ContractsDesk.vue?raw'

describe('the look around one contract', () => {
  it('gives its own page the room at the sides that the desk has', () => {
    expect(page).toMatch(/\.gcp \{[^}]*padding: 16px 16px 32px;/)
  })
  it('asks for a choice in Plex Sans', () => {
    expect(desk).toMatch(/\.cd-note \{[^}]*'IBM Plex Sans'/)
  })
})
