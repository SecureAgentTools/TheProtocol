/**
 * Every page, photographed (§FESUITE shots; his ask 2026-10-13: "a whole playwright suite so if we run it we get
 * screenshots you can analyse for issues (aligning stuff correcting etc)"). The route sweep's pages and people (a
 * visitor, a member with an agent, the frame's admin), at the desktop's 1440 px and on a Pixel 7: each page opened,
 * held still for the picture (fonts, the images on screen, no toast, nothing still reading, the diagrams drawn), then a
 * picture of the screen, one of the whole page, and the layout readings a machine can make (support/layout.ts).
 *
 * A camera: it never clicks, its readings are LOOKS for a person to check in the picture, and a step fails only when its
 * picture could not be taken. What the route sweep judges (a refused call, a console error, a raw key, a sideways
 * scroll) is written down here too, never judged twice; only what no allowance can cover (an uncaught error, a 5xx, a
 * call lost in transport) still fails a test at its end, as everywhere in the suite.
 *
 * Everything goes to <out>/shots: per page one PNG of the screen and one JPEG of the whole page, shots.json (every page,
 * where it landed, what did not settle, its looks and what it said), looks.md (the looks by kind), index.html (the
 * pictures with their looks, one page) and, where the host has ImageMagick, a contact sheet per person and screen.
 * Not part of the nightly, which runs every lifecycle: the camera's tests skip unless FESUITE_SHOTS=1, so run it as
 * `FESUITE_SHOTS=1 python3 scripts/fesuite/run.py ... --grep shots_`.
 *
 *   FESUITE_SHOTS_CAP   pages per parameter source (default 8; the route sweep walks up to 40)
 *   FESUITE_SHOTS_ONLY  a regular expression over the paths to photograph (default: every page)
 */
import fs from 'node:fs'
import path from 'node:path'
import { execFileSync } from 'node:child_process'
import { test, expect } from '../support/fixtures'
import type { Page } from '@playwright/test'
import type { Steps, Tier } from '../support/steps'
import type { Capture } from '../support/capture'
import { createAgentApi, passReconsent, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { OUT_DIR, adminCredentials } from '../support/env'
import { openRoute } from '../support/ui'
import { NOT_DRIVEN, actingAgent, appRoutes, audienceOf, landsOnNotDriven, publicConfig, rawKeys, resolvedRoute, sideScroll, type Audience } from '../support/pages'
import { TAB_VIEWS, VISITOR_PARAM_PAGES, linkedPaths, walkedPaths } from '../support/routeSources'
import { layoutReading, lookCounts, stillForAPicture, type Look } from '../support/layout'

// a camera that ran once has its pictures: a retry would take the whole hour again for the same pictures
test.describe.configure({ retries: 0 })

/** The camera runs on demand only (the nightly runs every lifecycle, and an hour of pictures is not one). */
const ON_DEMAND = (): void => test.skip(process.env.FESUITE_SHOTS !== '1', 'the camera runs on demand: FESUITE_SHOTS=1')

const CAP = Number(process.env.FESUITE_SHOTS_CAP || 8)
const ONLY = process.env.FESUITE_SHOTS_ONLY ? new RegExp(process.env.FESUITE_SHOTS_ONLY) : null
const ROOT = path.join(OUT_DIR, 'shots')
const WHOLE_CAP_PX = 9_000

interface Shot {
  project: string; who: string; n: number; path: string; landed: string; resolved: string
  screen: string; whole: string; wholeNote: string; late: string[]; looks: Look[]; said: string[]
  rawKeys: string[]; sideways: number; at: string
}

/** One person on one screen: its folder, its numbered pictures, its record (written after every page). */
class Camera {
  readonly dir: string
  readonly shots: Shot[] = []
  /** The re-consent prompt waited for once this session (it opens on the first signed-in page, or never). */
  promptAsked = false
  constructor(readonly project: string, readonly who: string) {
    this.dir = path.join(ROOT, project, who)
    fs.mkdirSync(this.dir, { recursive: true })
  }
  name(n: number, p: string, ext: string): string {
    const slug = p.replace(/^\//, '').replace(/[^a-zA-Z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 80) || 'root'
    return `${String(n).padStart(3, '0')}-${slug}.${ext}`
  }
  save(): void {
    fs.writeFileSync(path.join(ROOT, `${this.project}-${this.who}.json`), JSON.stringify(this.shots, null, 1))
  }
}

/** Every refusal and console error is allowed (written down by the camera instead); what no allowance covers stays. */
function writeDownInsteadOfJudging(capture: Capture): void {
  capture.allow(/./, null, 'the camera writes refusals down for the pictures; the route sweep judges them')
  capture.allowConsole(/./, 'the camera writes console errors down for the pictures; the route sweep judges them')
}

/** What the page said since a checkpoint, allowed or not: refusals, console errors, uncaught errors, lost calls. */
function saidSince(capture: Capture, cp: ReturnType<Capture['checkpoint']>): string[] {
  return [
    ...capture.refused.slice(cp.refused).map((r) => `${r.method} ${r.path} answered ${r.status}`),
    ...capture.transport.slice(cp.transport).map((t) => `${t.method} ${t.path} failed in transport (${t.failure})`),
    ...capture.pageErrors.slice(cp.pageErrors).map((e) => `uncaught ${e.text}`),
    ...capture.consoleErrors.slice(cp.consoleErrors).map((c) => `console error: ${c.text}`),
  ].slice(0, 12)
}

/**
 * The whole page: the document when it scrolls; otherwise the page's main scrolling box opened up for the picture (its
 * height and its ancestors' let go for the moment of the picture, then put back), which is how a view that scrolls
 * inside a box is seen whole; nothing when the screen IS the whole page. Capped at WHOLE_CAP_PX tall. Returns how.
 */
async function wholePage(page: Page, file: string): Promise<string> {
  const how = await page.evaluate(() => {
    const doc = document.documentElement
    if (doc.scrollHeight > window.innerHeight + 4) return { mode: 'the document', h: doc.scrollHeight }
    let best: HTMLElement | null = null
    for (const el of Array.from(document.querySelectorAll<HTMLElement>('body *'))) {
      const cs = getComputedStyle(el)
      if (!['auto', 'scroll'].includes(cs.overflowY)) continue
      if (el.scrollHeight <= el.clientHeight + 4 || el.clientHeight < window.innerHeight * 0.5) continue
      if (!best || el.scrollHeight > best.scrollHeight) best = el
    }
    if (!best) return { mode: 'screen', h: window.innerHeight }
    best.setAttribute('data-shots-open', '')
    for (let e = best.parentElement; e; e = e.parentElement) e.setAttribute('data-shots-open-up', '')
    const st = document.createElement('style')
    st.id = 'fesuite-shots-open'
    st.textContent = '[data-shots-open], [data-shots-open-up] { height: auto !important; max-height: none !important; overflow: visible !important; }'
    document.head.appendChild(st)
    const label = `${best.tagName.toLowerCase()}.${(best.getAttribute('class') || '').split(/\s+/)[0]}`
    return { mode: `opened ${label}`, h: document.documentElement.scrollHeight }
  })
  if (how.mode === 'screen') return 'the screen is the whole page'
  const width = page.viewportSize()?.width || 1440
  const height = Math.min(how.h, WHOLE_CAP_PX)
  try {
    await page.screenshot({ path: file, type: 'jpeg', quality: 72, fullPage: true, animations: 'disabled', caret: 'hide', scale: 'css',
      clip: { x: 0, y: 0, width, height } })
  } finally {
    await page.evaluate(() => {
      document.getElementById('fesuite-shots-open')?.remove()
      for (const e of Array.from(document.querySelectorAll('[data-shots-open], [data-shots-open-up]'))) {
        e.removeAttribute('data-shots-open'); e.removeAttribute('data-shots-open-up')
      }
    }).catch(() => {})
  }
  return `${how.mode}, ${how.h} px${how.h > WHOLE_CAP_PX ? ` (cut at ${WHOLE_CAP_PX})` : ''}`
}

/** One page: opened, held still, photographed twice, read. The step fails only when a picture could not be taken. */
async function photograph(page: Page, steps: Steps, capture: Capture, cam: Camera, tier: Tier, p: string): Promise<void> {
  if (ONLY && !ONLY.test(p)) return
  const n = cam.shots.length + 1
  await steps.check(`shot${p}`, tier, async () => {
    const cp = capture.checkpoint()
    const landed = await openRoute(page, p)
    const late = await stillForAPicture(page)
    // The legal re-consent prompt opens once /developers/me has answered, which can be after openRoute's one look, and
    // the suite's locator handler answers it only before an action (the camera takes none): the frame admin's every page
    // was a picture of the prompt (fes-20261013T112048Z-c20a). A signed-in page waits for it a moment, once per session,
    // and a person's "Later" (nothing is written to the account) clears it before the pictures.
    if (cam.who !== 'visitor' && !cam.promptAsked) {
      // once per session: waited on every page, a member who never meets the prompt cost 4 s a page (the rerun of
      // 2026-10-13 took 387 s where 135 s did)
      cam.promptAsked = true
      await page.locator('[data-testid="legal-reconsent-later"]').first().waitFor({ state: 'visible', timeout: 4_000 }).catch(() => {})
    }
    if (cam.who !== 'visitor' && await passReconsent(page)) await stillForAPicture(page, 5_000)
    const resolved = await resolvedRoute(page)
    const screen = cam.name(n, p, 'png')
    await page.screenshot({ path: path.join(cam.dir, screen), type: 'png', animations: 'disabled', caret: 'hide', scale: 'css' })
    const looks = await layoutReading(page, cam.project === 'phone')
    const keys = await rawKeys(page)
    const sideways = await sideScroll(page)
    const whole = cam.name(n, p, 'jpg')
    const wholeNote = await wholePage(page, path.join(cam.dir, whole))
    const said = saidSince(capture, cp)
    cam.shots.push({ project: cam.project, who: cam.who, n, path: p, landed, resolved: resolved.name, screen,
      whole: fs.existsSync(path.join(cam.dir, whole)) ? whole : '', wholeNote, late, looks, said, rawKeys: keys, sideways,
      at: new Date().toISOString() })
    cam.save()
    const line = [landed.split('?')[0] === p.split('?')[0] ? 'photographed' : `photographed where it landed, ${landed}`,
      looks.length ? `${looks.length} look(s): ${lookCounts(looks)}` : 'no look',
      late.length ? `not settled: ${late.join(', ')}` : '',
      said.length ? `${said.length} thing(s) said` : '',
      keys.length ? `${keys.length} raw key(s)` : '', sideways > 1 ? `sideways ${sideways}px` : '']
    return line.filter(Boolean).join('; ')
  })
}

/** The pages one person may open, as the router lists them (the route sweep's rule), and the tab views among them. */
async function pagesFor(page: Page, steps: Steps, audience: Audience, tier: Tier): Promise<string[]> {
  const all = await appRoutes(page)
  const cfg = await publicConfig(page)
  const out: string[] = []
  for (const r of all.filter((x) => audienceOf(x) === audience)) {
    const away = NOT_DRIVEN[r.path] || landsOnNotDriven(r, cfg)
    if (away) { steps.notMeasured(`shot${r.path}`, tier, `not opened headless: ${away}`); continue }
    out.push(r.path)
    for (const v of TAB_VIEWS[r.path] || []) out.push(`${r.path}?tab=${v.tab}`)
  }
  return out
}

/** The pages behind a route parameter, filled the way a person reaches them (the route sweep's sources), capped. */
async function paramPagesFor(page: Page, steps: Steps, tier: Tier): Promise<string[]> {
  const routes = await appRoutes(page, { withParams: true })
  const cfg = await publicConfig(page)
  const out: string[] = []
  for (const src of VISITOR_PARAM_PAGES) {
    const info = routes.find((r) => r.path === src.route)
    if (!info) { steps.notMeasured(`shot-params${src.route}`, tier, 'the router no longer has this route'); continue }
    const away = NOT_DRIVEN[src.route] || landsOnNotDriven(info, cfg)
    if (away) { steps.notMeasured(`shot-params${src.route}`, tier, `not opened headless: ${away}`); continue }
    const cap = Math.min(src.cap, CAP)
    const paths = 'links' in src ? await linkedPaths(page, src.links, src.match, cap) : await walkedPaths(page, src.start, src.next, src.match, cap)
    if (!paths.length) steps.notMeasured(`shot-params${src.route}`, tier, 'its source yielded no page')
    for (const p of paths) if (!out.includes(p)) out.push(p)
  }
  return out
}

/** The contact sheets, the looks by kind and the index, from every record under ROOT (each test rewrites them). */
function writeIndex(cam: Camera): void {
  const records = fs.readdirSync(ROOT).filter((f) => f.endsWith('.json') && f !== 'shots.json')
  const shots: Shot[] = records.flatMap((f) => { try { return JSON.parse(fs.readFileSync(path.join(ROOT, f), 'utf8')) } catch { return [] } })
  fs.writeFileSync(path.join(ROOT, 'shots.json'), JSON.stringify(shots, null, 1))
  const byKind = new Map<string, string[]>()
  for (const s of shots) {
    for (const l of s.looks) {
      const k = byKind.get(l.kind) || []
      k.push(`- ${s.project}/${s.who} ${s.path} (${s.screen}): ${l.where}: ${l.detail}`)
      byKind.set(l.kind, k)
    }
    if (s.late.length) {
      const k = byKind.get('not-settled') || []
      k.push(`- ${s.project}/${s.who} ${s.path} (${s.screen}): ${s.late.join(', ')}`)
      byKind.set('not-settled', k)
    }
  }
  const md = [`# Looks (${shots.length} pages)`, '', ...Array.from(byKind, ([k, v]) => [`## ${k} (${v.length})`, '', ...v, ''].join('\n'))]
  fs.writeFileSync(path.join(ROOT, 'looks.md'), md.join('\n') + '\n')
  const esc = (t: string) => t.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c] as string))
  const rows = shots.map((s) => `<section><h2>${esc(`${s.project} / ${s.who} / ${s.path}`)}</h2>
<p>${esc(`landed ${s.landed} (${s.resolved}); ${s.wholeNote}${s.late.length ? `; not settled: ${s.late.join(', ')}` : ''}`)}</p>
${s.looks.length ? `<ul>${s.looks.map((l) => `<li><b>${esc(l.kind)}</b> ${esc(l.where)}: ${esc(l.detail)}</li>`).join('')}</ul>` : ''}
${s.said.length ? `<ul class="said">${s.said.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
<a href="${esc(`${s.project}/${s.who}/${s.screen}`)}"><img loading="lazy" src="${esc(`${s.project}/${s.who}/${s.screen}`)}"></a>
${s.whole ? `<a href="${esc(`${s.project}/${s.who}/${s.whole}`)}">the whole page</a>` : ''}</section>`)
  fs.writeFileSync(path.join(ROOT, 'index.html'), `<!doctype html><meta charset="utf-8"><title>Console shots</title>
<style>body{font:13px system-ui;background:#111;color:#ddd;margin:16px}section{border-top:1px solid #333;padding:8px 0}
img{max-width:720px;border:1px solid #333}h2{font-size:14px;margin:4px 0}li b{color:#fc6}.said li{color:#f88}</style>
<h1>Console shots: ${shots.length} pages</h1>${rows.join('\n')}\n`)
  // one contact sheet for this person on this screen, when the host has ImageMagick (bounded; a missing tool is fine)
  const files = cam.shots.map((s) => path.join(cam.dir, s.screen)).filter((f) => fs.existsSync(f))
  if (!files.length) return
  const tile = cam.project === 'phone' ? '8x' : '5x'
  const geom = cam.project === 'phone' ? '196x+4+4' : '360x+4+4'
  try {
    execFileSync('nice', ['-n', '19', 'montage', '-label', '%t', '-geometry', geom, '-tile', tile, '-background', '#111', '-fill', '#ddd',
      '-pointsize', '10', ...files, path.join(ROOT, `sheet-${cam.project}-${cam.who}.jpg`)], { timeout: 180_000, stdio: 'ignore' })
  } catch { /* no ImageMagick, or it gave up: the index still holds every picture */ }
}

test('shots_visitor @phone', async ({ page, steps, capture }) => {
  ON_DEMAND()
  test.setTimeout(60 * 60_000)
  writeDownInsteadOfJudging(capture)
  const cam = new Camera(test.info().project.name, 'visitor')
  await openRoute(page, '/login')
  const pages = await pagesFor(page, steps, 'visitor', 'ui:public')
  pages.push(...await paramPagesFor(page, steps, 'ui:public'))
  for (const p of pages) await photograph(page, steps, capture, cam, 'ui:public', p)
  writeIndex(cam)
  expect(cam.shots.length, 'pages photographed').toBeGreaterThan(0)
  steps.assertChecks()
})

test('shots_member @phone', async ({ page, context, steps, capture, api }) => {
  ON_DEMAND()
  test.setTimeout(60 * 60_000)
  writeDownInsteadOfJudging(capture)
  const cam = new Camera(test.info().project.name, 'member')
  const dev = await registerDeveloper(api, 'shotsmember')
  const agent = await createAgentApi(api, dev, 'shots')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  await steps.run('member-acts-as-its-agent', 'ui:developer', async () => {
    await openRoute(page, '/my-agents')
    await expect.poll(() => actingAgent(page), { timeout: 30_000 }).toBe(agent.did)
    return 'the console acts as the member\'s own agent'
  })
  const pages = await pagesFor(page, steps, 'member', 'ui:developer')
  const did = encodeURIComponent(agent.did)
  pages.push(`/agent/${did}`, `/agent-profile/${did}`, `/agent/${did}/ci-cd`)
  for (const p of pages) await photograph(page, steps, capture, cam, 'ui:developer', p)
  writeIndex(cam)
  expect(cam.shots.length, 'pages photographed').toBeGreaterThan(0)
  steps.assertChecks()
})

test('shots_admin @phone', async ({ page, context, steps, capture, api }) => {
  ON_DEMAND()
  test.setTimeout(60 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('shots-admin', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  writeDownInsteadOfJudging(capture)
  const cam = new Camera(test.info().project.name, 'admin')
  // the frame admin is shared: logged in over the API and never signed out (a sign-out revokes its tokens everywhere)
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  await openRoute(page, '/mission-control')
  const pages = await pagesFor(page, steps, 'admin', 'ui:admin')
  for (const p of pages) await photograph(page, steps, capture, cam, 'ui:admin', p)
  writeIndex(cam)
  expect(cam.shots.length, 'pages photographed').toBeGreaterThan(0)
  steps.assertChecks()
})
