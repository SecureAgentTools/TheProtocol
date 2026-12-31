/**
 * V0691: a component a template uses is loaded by that file, or registered for the whole app. An unloaded one is painted as an empty
 * unknown tag, with only a warning in the console.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { parse } from '@vue/compiler-sfc'

const SRC = path.resolve(__dirname, '..')
const BUILT_IN = ['Transition', 'TransitionGroup', 'KeepAlive', 'Teleport', 'Suspense', 'RouterLink', 'RouterView']
const GLOBAL = [...readFileSync(path.join(SRC, 'main.ts'), 'utf8').matchAll(/app\.component\(\s*['"](\w+)['"]/g)].map((m) => m[1]!)

const vueFiles = (dir: string): string[] =>
  readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name)
    return e.isDirectory() ? vueFiles(p) : e.name.endsWith('.vue') ? [p] : []
  })

/** the component tags of the template, `<x-y>` read as XY */
function used(node: any, found: Set<string> = new Set()): Set<string> {
  if (node?.type === 1 && (/^[A-Z]/.test(node.tag) || node.tag.includes('-'))) {
    found.add(node.tag.replace(/(^|-)(\w)/g, (_: string, _dash: string, c: string) => c.toUpperCase()))
  }
  for (const child of node?.children ?? []) used(child, found)
  return found
}

function unloaded(source: string, name: string): string[] {
  const { descriptor } = parse(source)
  const script = `${descriptor.scriptSetup?.content ?? ''}\n${descriptor.script?.content ?? ''}`
    .replace(/\/\*[\s\S]*?\*\/|(^|[^:])\/\/.*$/gm, '$1')
  return [...used(descriptor.template?.ast)]
    .filter((tag) => !BUILT_IN.includes(tag) && !GLOBAL.includes(tag) && tag !== name && !new RegExp(`\\b${tag}\\b`).test(script))
    .sort()
}

describe('every component a template uses is loaded', () => {
  it('finds one that is not', () => {
    const sfc = '<script setup lang="ts">\nimport Here from "./Here.vue" // Gone\n</script>\n<template><Here /><Gone /><also-gone /></template>'
    expect(unloaded(sfc, 'Sample')).toEqual(['AlsoGone', 'Gone'])
    expect(GLOBAL).toContain('NeuralIcon')
  })

  it('in every single-file component of the console', () => {
    const files = vueFiles(SRC)
    expect(files.length).toBeGreaterThan(500)
    const missing = files.flatMap((f) => unloaded(readFileSync(f, 'utf8'), path.basename(f, '.vue')).map((t) => `${path.relative(SRC, f)}: <${t}>`))
    expect(missing).toEqual([])
  }, 60_000)
})
