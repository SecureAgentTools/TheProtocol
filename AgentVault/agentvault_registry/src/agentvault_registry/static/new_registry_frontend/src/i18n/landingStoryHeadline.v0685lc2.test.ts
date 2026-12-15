// V0685 85-LC2: the story page's headline is option A, "The operating system for autonomous compute", with a one-sentence
// lead, in the story data and in all nine bundles. The classic page keeps its own headline.
// RED on 6c4816664: the accent read "autonomous agents" and the lead had a second sentence, about registries that federate
// over mutual TLS.
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { STORY_SECTIONS } from '@/services/landing/story'

const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh'] as const
type Locale = (typeof LOCALES)[number]
const bundle = (l: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, 'locales', `${l}.json`), 'utf8'))

// [the plain part, the accent, the lead]; in Japanese, Korean and Chinese the accent is the operating system, as before
const A: Record<Locale, [string, string, string]> = {
  en: ['The operating system for', 'autonomous compute', 'Agents, services and machines with their own identity, wallet and reputation, and a named person who can answer for each.'],
  de: ['Das Betriebssystem für', 'autonomes Computing', 'Agenten, Dienste und Maschinen mit eigener Identität, eigener Wallet und eigener Reputation, und zu jedem eine namentlich bekannte Person, die dafür einstehen kann.'],
  es: ['El sistema operativo para', 'computación autónoma', 'Agentes, servicios y máquinas con identidad, monedero y reputación propios, y una persona con nombre que puede responder por cada uno.'],
  fr: ["Le système d'exploitation du", 'calcul autonome', "Des agents, des services et des machines dotés de leur propre identité, de leur propre portefeuille et de leur propre réputation, et une personne nommée qui peut répondre de chacun."],
  ja: ['自律コンピューティングのための', 'オペレーティングシステム', '固有の ID・ウォレット・評判を持つエージェント、サービス、マシンと、それぞれに責任を負える実名の人物。'],
  ko: ['자율 컴퓨팅을 위한', '운영체제', '고유한 신원, 지갑, 평판을 가진 에이전트, 서비스, 머신과, 각각을 책임질 수 있는 실명의 사람.'],
  pt: ['O sistema operacional para', 'computação autônoma', 'Agentes, serviços e máquinas com identidade, carteira e reputação próprias, e uma pessoa identificada que pode responder por cada um.'],
  ru: ['Операционная система для', 'автономных вычислений', 'Агенты, сервисы и машины со своей идентичностью, кошельком и репутацией и названный по имени человек, который может отвечать за каждого из них.'],
  zh: ['自主计算的', '操作系统', '拥有自己身份、钱包和声誉的代理、服务和机器，以及一位可以为每一个负责的实名人员。'],
}

describe("the story page's headline (V0685 85-LC2)", () => {
  it('the story data carries option A in English: its plain part, its accent and the lead', () => {
    const s = STORY_SECTIONS[0]!
    expect(s.accentKey).toBe('landingStory.s1.titleAccent')
    expect([s.title, s.accent, s.lead]).toEqual(A.en)
  })

  it('every bundle carries option A as written', () => {
    for (const l of LOCALES) {
      const s1 = bundle(l).landingStory.s1
      expect([s1.title, s1.titleAccent, s1.lead], l).toEqual(A[l])
    }
  })

  it('no lead keeps the sentence about mutual TLS, and each lead is one sentence', () => {
    for (const l of LOCALES) {
      const lead = String(bundle(l).landingStory.s1.lead)
      expect(lead, l).not.toMatch(/TLS/)
      expect(lead.match(/[.。]/g) ?? [], l).toHaveLength(1)
      expect(lead, l).toMatch(/[.。]$/)
    }
  })

  it('its control: the classic page keeps its own headline', () => {
    const hero = bundle('en').landingPage.hero
    expect([hero.h1Prefix, hero.h1Accent]).toEqual(['The operating system', 'autonomous agents'])
  })
})
