import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { buildPayUri, parsePayUri, payRef } from './usePocketNfc'

/**
 * V0683 83-PB: a payment request may name the permit or plan it pays under, and the pay page shows it beside the
 * machine's registered name before the biometric step. The reference rides the link as written when it is short and
 * printable, and is dropped otherwise; the send sheet shows it only for the address the request named.
 */
describe('the permit or plan on a payment request', () => {
  it('round-trips through the link', () => {
    const uri = buildPayUri({ to: 'did:theprotocol:sbx-alpha:forklift', amount: '2', permit: 'att_dock-a', plan: 'pallets/dock-a#2' })
    const back = parsePayUri(uri)!
    expect(back.to).toBe('did:theprotocol:sbx-alpha:forklift')
    expect(back.permit).toBe('att_dock-a')
    expect(back.plan).toBe('pallets/dock-a#2')
  })

  it('a reference that is long, multi-line or opens with a symbol is dropped, and an old link reads none', () => {
    expect(payRef('x'.repeat(121))).toBeUndefined()
    expect(payRef('a\nb')).toBeUndefined()
    expect(payRef('<script>')).toBeUndefined()
    expect(payRef('  ')).toBeUndefined()
    expect(payRef(7)).toBeUndefined()
    expect(payRef(' plan-1 ')).toBe('plan-1')
    const old = parsePayUri('https://x/ui#/pocket/pay?to=did%3Atheprotocol%3Aa&amount=1')!
    expect(old.permit).toBeUndefined()
    expect(old.plan).toBeUndefined()
    expect(buildPayUri({ to: 'did:theprotocol:a', permit: '<x>' })).not.toContain('permit')
  })

  it('the send sheet draws the machine notice before the confirm, and gives it the reference only for the named address', () => {
    const src = fs.readFileSync(path.resolve(__dirname, '../views/pocket/PocketSend.vue'), 'utf8')
    const notice = src.indexOf('<PayMachineNotice')
    const confirm = src.indexOf("lock.enabled.value ? 'mdi:fingerprint'")
    const sendMode = src.indexOf(`<template v-if="mode === 'send'">`)
    expect(sendMode).toBeGreaterThan(-1)
    expect(notice).toBeGreaterThan(sendMode)
    expect(confirm).toBeGreaterThan(notice)
    const tag = src.slice(notice, src.indexOf('/>', notice))
    expect(tag).toContain(`:permit="toDid === payRefDid ? payPermit : ''"`)
    expect(tag).toContain(`:plan="toDid === payRefDid ? payPlan : ''"`)
  })
})
