// V0667 the public pages readable without JavaScript (order gwo_a9f121caa4138ec9b369814c): one route's OWN view, rendered by Vue's server
// renderer with the app's own routes, i18n (en, bundled) and components. No headless browser, and nothing reaches the network: a server render
// runs no mounted hook, so the views' reads never start, and the stand-ins (noNetwork.ts) refuse any that a setup starts. The router is a
// guard-free copy of the app's (same routes, same views): its guards decide sign-in and switches, and every page here is public.
import { createSSRApp, h, type Component } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import appRouter from '@/router'
import i18n from '@/i18n'
import NeuralIcon from '@/components/ui/NeuralIcon.vue'
import NeuralCard from '@/components/ui/NeuralCard.vue'
import { descriptionOf, omitLive, omitRegions, pageText, type LiveRegion } from './document'

export interface Rendered {
  body: string                 // the view's HTML, live regions left out
  title: string
  description: string
}

function fill(route: string, params: Record<string, string>): string {
  return route.replace(/\/:([A-Za-z]+)\??/g, (_m, n) => (params[n] ? `/${params[n]}` : '')) || '/'
}

async function resolved(c: unknown): Promise<Component> {
  const looksLazy = typeof c === 'function' && !('setup' in (c as object)) && !('render' in (c as object)) && !('__vccOpts' in (c as object))
  if (!looksLazy) return c as Component
  const mod: any = await (c as () => Promise<unknown>)()
  return (mod?.default ?? mod) as Component
}

export async function renderPage(route: string, params: Record<string, string> = {}): Promise<Rendered> {
  const router = createRouter({ history: createMemoryHistory(), routes: appRouter.options.routes })
  const failure = await router.push(fill(route, params))
  if (failure) throw new Error(`${route}: the navigation failed (${String(failure)})`)
  const current = router.currentRoute.value
  const leafRecord = current.matched[current.matched.length - 1]
  if (!leafRecord?.components?.default) throw new Error(`${route}: no view to render`)
  const view = await resolved(leafRecord.components.default)
  const p = leafRecord.props?.default
  const props = p === true ? { ...current.params } : typeof p === 'function' ? p(current) : typeof p === 'object' && p ? p : {}

  const body = await renderView(view, props, router)

  const h1 = body.match(/<h1\b[^>]*>([\s\S]*?)<\/h1>/i)
  const title = String((current.meta as any)?.title || (h1 ? pageText(h1[1]) : '') || route).trim()
  return { body, title, description: descriptionOf(body) }
}

/** A view rendered by Vue's server renderer with the app's own router, i18n and global components; live regions left out. */
async function renderView(view: Component, props: Record<string, unknown>, router: Router): Promise<string> {
  const app = createSSRApp({ render: () => h(view as any, props) })
  app.component('NeuralIcon', NeuralIcon)
  app.component('NeuralCard', NeuralCard)
  app.use(createPinia())
  app.use(router)
  app.use(i18n)
  app.config.warnHandler = () => {}
  return omitLive(await renderToString(app))
}

/** The story page's live regions: left out of its static render (the figures, the status, the strips: the app reads them when it mounts). Each is
 *  found by a test id the story components' own tests hold, so a rename there fails the gate here rather than shipping a placeholder. */
export const STORY_LIVE: LiveRegion[] = [
  { id: 'story-pill' },                                   // the header's "Live · release" pill
  { id: 'story-badge-release', sep: true },               // the hero's "Beta · release"
  { id: 'story-stats' },                                  // the four figures under the hero
  { id: 'story-status' },                                 // "Reading the services" and the status link
  { id: 'story-strips' },                                 // the listings, ticker and ledger strips (closed, filled by reads)
  { id: 'story-math-fee-local', up: true },               // the two fee rates, each in its labelled row
  { id: 'story-math-fee-cross', up: true },
  { id: 'story-connect-sdk-version' },                    // the SDK's version
  { id: 'story-connect-proxy-counts' },                   // "n sources, n sinks, n actions"
  { id: 'story-connect-mcp-body' },                       // "n tools in n groups ..."
  { id: 'story-check-supply-value' },                     // the supply drift figure
  { id: 'story-check-iso-body' },                         // "Self-assessed against n sub-clauses ..."
  { id: 'story-run-release', sep: true },                 // "Active development · release"
  { sel: '.gx' },                                         // the glitch overlay: a canvas and its layers, drawn by the app after it mounts
  { sel: 'canvas' },                                      // and any other canvas: nothing to draw on the server
]

/** V0685 85-LC3: the STORY landing page, rendered from its own view (views/landing/LandingStory.vue). The root route picks its view by the
 *  registry-config, which the static step does not have (it reads `classic`), so the story view is taken directly; it is rendered at the
 *  root route, where its links resolve as they do in the app. A server render runs no mounted hook: the globe, the live strips' reads and the
 *  glitch overlay's timers never start. */
export async function renderStoryLanding(): Promise<Rendered> {
  const router = createRouter({ history: createMemoryHistory(), routes: appRouter.options.routes })
  const failure = await router.push('/')
  if (failure) throw new Error(`/: the navigation failed (${String(failure)})`)
  const view = await resolved((await import('@/views/landing/LandingStory.vue')).default)
  const body = omitRegions(await renderView(view, {}, router), STORY_LIVE)
  const h1 = body.match(/<h1\b[^>]*>([\s\S]*?)<\/h1>/i)
  return { body, title: (h1 ? pageText(h1[1]) : '') || 'TheProtocol', description: descriptionOf(body) }
}
