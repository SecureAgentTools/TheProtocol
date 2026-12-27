// V0689 89-CP: a contract template's form. A version carries the terms both sides agree to and, optionally, a JSON Schema (terms_schema) for the
// ones the user of the template fills in (routers/contract_templates.py validate_terms_against). Pure: what to ask, what to send, what is missing.

import { oneReading, twoReadings } from './form'

export type FieldKind = 'text' | 'long' | 'number' | 'integer' | 'date' | 'choice' | 'yesno' | 'lines' | 'json'
export interface Field { name: string; label: string; help: string; kind: FieldKind; required: boolean; choices: Array<string | number> }
export type Values = Record<string, string | boolean>

const LONG = 120
const rec = (v: unknown): Record<string, any> => (v && typeof v === 'object' && !Array.isArray(v) ? v as Record<string, any> : {})
const words = (name: string) => {
  const s = name.replace(/[_-]+/g, ' ').trim()
  return s ? s[0].toUpperCase() + s.slice(1) : name
}

function kindOf(p: Record<string, any>): FieldKind {
  if (Array.isArray(p.enum) && p.enum.length) return 'choice'
  const type = Array.isArray(p.type) ? p.type.find((t: string) => t !== 'null') : p.type
  if (type === 'number' || type === 'integer') return type
  if (type === 'boolean') return 'yesno'
  if (type === 'array') return !p.items || rec(p.items).type === 'string' ? 'lines' : 'json'
  if (type === 'object') return 'json'
  if (p.format === 'date') return 'date'
  if (p.format === 'textarea' || Number(p.maxLength) > LONG || Number(p.minLength) > LONG) return 'long'
  return 'text'
}

/** One field per property of the form, in the form's own order; a required name the form does not describe is a text field. */
export function fieldsOf(schema: unknown): Field[] {
  const s = rec(schema)
  const props = rec(s.properties)
  const required = Array.isArray(s.required) ? (s.required as string[]) : []
  const names = [...Object.keys(props), ...required.filter(n => !(n in props))]
  return names.map(name => {
    const p = rec(props[name])
    return {
      name, label: typeof p.title === 'string' && p.title ? p.title : words(name),
      help: typeof p.description === 'string' ? p.description : '',
      kind: kindOf(p), required: required.includes(name), choices: Array.isArray(p.enum) ? p.enum : [],
    }
  })
}

const shown = (v: unknown): string => {
  if (v === null || v === undefined) return ''
  if (Array.isArray(v)) return v.every(x => typeof x !== 'object') ? v.join('\n') : JSON.stringify(v, null, 2)
  return typeof v === 'object' ? JSON.stringify(v, null, 2) : String(v)
}

/** What the fields start with: the version's own terms where it has them. */
export function startValues(fields: Field[], terms: unknown): Values {
  const t = rec(terms)
  const written = (f: Field) => (f.kind === 'number' ? oneReading(shown(t[f.name])) : shown(t[f.name]))
  return Object.fromEntries(fields.map(f => [f.name, f.kind === 'yesno' ? t[f.name] === true : written(f)]))
}

/** The version's terms nobody is asked about: what both sides agree to. */
export function fixedOf(terms: unknown, fields: Field[]): Array<{ name: string; value: string }> {
  const asked = new Set(fields.map(f => f.name))
  return Object.entries(rec(terms))
    .filter(([name, value]) => !asked.has(name) && name !== 'template_provenance' && shown(value) !== '')
    .map(([name, value]) => ({ name: words(name), value: shown(value) }))
}

function parsed(f: Field, raw: string | boolean): { ok: boolean; value?: unknown; two?: { big: string; small: string } } {
  if (f.kind === 'yesno') return { ok: true, value: raw === true }
  const s = String(raw ?? '').trim()
  if (!s) return { ok: true }
  if (f.kind === 'number' || f.kind === 'integer') {
    const two = twoReadings(s)      // "1.000" is not guessed
    if (two) return { ok: false, two }
    const n = Number(s.replace(',', '.'))
    return Number.isFinite(n) && (f.kind === 'number' || Number.isInteger(n)) ? { ok: true, value: n } : { ok: false }
  }
  if (f.kind === 'choice') {
    const hit = f.choices.find(c => String(c) === s)
    return hit === undefined ? { ok: false } : { ok: true, value: hit }
  }
  if (f.kind === 'lines') return { ok: true, value: s.split('\n').map(x => x.trim()).filter(Boolean) }
  if (f.kind === 'json') {
    try { return { ok: true, value: JSON.parse(s) } } catch { return { ok: false } }
  }
  return { ok: true, value: s }
}

/** The terms_overrides to send: what was filled in; an empty field sends nothing (the version's own value stays). */
export function overridesOf(fields: Field[], values: Values): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const f of fields) {
    const p = parsed(f, values[f.name])
    if (p.ok && p.value !== undefined) out[f.name] = p.value
  }
  return out
}

/** The labels that keep the offer from being sent: a required field left empty, a number that can be read as two, or a value its kind
 *  cannot read. */
export function wrongOf(fields: Field[], values: Values): { empty: string[]; unclear: Array<{ label: string; big: string; small: string }>; unreadable: string[] } {
  const empty: string[] = []
  const unclear: Array<{ label: string; big: string; small: string }> = []
  const unreadable: string[] = []
  for (const f of fields) {
    const p = parsed(f, values[f.name])
    if (p.two) unclear.push({ label: f.label, ...p.two })
    else if (!p.ok) unreadable.push(f.label)
    else if (f.required && f.kind !== 'yesno' && (p.value === undefined || (Array.isArray(p.value) && !p.value.length))) empty.push(f.label)
  }
  return { empty, unclear, unreadable }
}
