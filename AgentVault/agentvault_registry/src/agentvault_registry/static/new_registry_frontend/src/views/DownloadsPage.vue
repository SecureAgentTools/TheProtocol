<template>
  <div class="dl" data-testid="downloads-page">
    <div class="dl-ambient" aria-hidden="true">
      <div class="dl-grid"></div>
      <div class="dl-glow"></div>
      <div class="dl-vignette"></div>
    </div>
    <StoryHeader />
    <main id="main-content" class="dl-main" tabindex="-1">
      <header class="dl-hero">
        <p class="dl-eyebrow"><ProtocolMark :size="18" class="dl-eyebrow-mark" aria-hidden="true" />{{ t('downloads.eyebrow', 'Downloads') }}</p>
        <h1 class="dl-title">{{ t('downloads.title', 'Run it yourself') }}</h1>
        <p class="dl-lede">{{ t('downloads.lede', 'What the network publishes to run or build with: each download with its size, its SHA-256 and the one line that checks it.') }}</p>
        <div class="dl-rule" aria-hidden="true"></div>
        <nav class="dl-jump" :aria-label="t('downloads.jump', 'On this page')" data-testid="downloads-jump">
          <button type="button" class="dl-jump-item" @click="jump('kit')"><span class="dl-n">01</span>{{ t('downloads.kit.title', 'Frame kit') }}</button>
          <button type="button" class="dl-jump-item" @click="jump('images')"><span class="dl-n">02</span>{{ t('downloads.images.title', 'Release images') }}</button>
          <button type="button" class="dl-jump-item" @click="jump('files')"><span class="dl-n">03</span>{{ t('downloads.files.title', 'Files this registry serves') }}</button>
          <button type="button" class="dl-jump-item" @click="jump('sdk')"><span class="dl-n">04</span>{{ t('downloads.sdk.title', 'Python SDK') }}</button>
          <button type="button" class="dl-jump-item" @click="jump('tool')"><span class="dl-n">05</span>{{ t('downloads.tool.title', 'Operator tool') }}</button>
        </nav>
      </header>

      <!-- 01: the frame kit, from the signed release document (this origin first, then the apex's address) -->
      <section id="dl-kit" class="dl-part" aria-labelledby="dl-kit-h" data-testid="downloads-kit">
        <div class="dl-part-head"><span class="dl-n">01</span><h2 id="dl-kit-h" class="dl-part-h">{{ t('downloads.kit.title', 'Frame kit') }}</h2></div>
        <div class="dl-part-body">
          <p class="dl-what">{{ t('downloads.kit.what', "A whole frame's software in one tarball: the registry, the ledger, the event store, the auditor, the directory, the scripts that stand a frame up and update it, the SDK and the operator tool.") }}</p>
          <article v-if="release" class="dl-item" data-testid="download-kit">
            <div class="dl-item-head">
              <span class="dl-state dl-state--ready" aria-hidden="true"></span>
              <DlGlyph name="kit" class="dl-item-glyph" />
              <span class="dl-file">{{ release.kit.filename }}</span>
              <span class="dl-tag" data-testid="download-kit-version">{{ release.version }}</span>
            </div>
            <dl class="dl-facts">
              <div><dt>{{ t('downloads.fact.size', 'Size') }}</dt><dd :title="bytes(release.kit.sizeBytes)" data-testid="download-kit-size">{{ size(release.kit.sizeBytes) }}</dd></div>
              <div v-if="release.releasedAt"><dt>{{ t('downloads.fact.released', 'Released') }}</dt><dd>{{ day(release.releasedAt) }}</dd></div>
              <div v-if="registryOf(release)"><dt>{{ t('downloads.fact.registry', 'Registry') }}</dt><dd>{{ registryOf(release) }}</dd></div>
              <div class="dl-facts-wide"><dt>SHA-256</dt><dd class="dl-hash" data-testid="download-kit-sha256">{{ release.kit.sha256 }}</dd></div>
            </dl>
            <div class="dl-doors">
              <a :href="safeExternalUrl(release.kit.url)" class="dl-door dl-door--get" data-testid="download-kit-link"><DlGlyph name="download" />{{ t('downloads.door.download', 'Download') }}</a>
              <a :href="safeExternalUrl(RELEASE_DOC_URL)" target="_blank" rel="noopener" class="dl-door" data-testid="download-kit-document"><DlGlyph name="seal" />{{ t('downloads.kit.document', 'Signed release document') }}</a>
              <RouterLink :to="DOWNLOADS_DOC" class="dl-door"><DlGlyph name="doc" />{{ t('downloads.door.howToCheck', 'How to check it') }}</RouterLink>
            </div>
            <div v-if="kitCheck" class="dl-cmd" data-testid="download-kit-check">
              <span class="dl-cmd-k">{{ t('downloads.cmd.check', 'Check') }}</span><code>{{ kitCheck }}</code>
              <button v-if="canCopy" type="button" class="dl-copy" @click="copy('kit', kitCheck)"><DlGlyph :name="copied === 'kit' ? 'done' : 'copy'" />{{ copied === 'kit' ? t('downloads.cmd.copied', 'Copied') : t('downloads.cmd.copy', 'Copy') }}</button>
            </div>
            <p class="dl-note">{{ t('downloads.kit.signed', 'These figures are read from the signed release document. Check its Ed25519 signature first, then the kit against its SHA-256.') }}</p>
          </article>
          <div v-else class="dl-unread" data-testid="download-kit-unread">
            <p>{{ releaseState === 'reading' ? t('downloads.reading', 'Reading') : t('downloads.kit.unread', "The kit's version, size and SHA-256 are in the signed release document.") }}</p>
            <div class="dl-doors">
              <a :href="safeExternalUrl(RELEASE_DOC_URL)" target="_blank" rel="noopener" class="dl-door" data-testid="download-kit-document"><DlGlyph name="seal" />{{ t('downloads.kit.document', 'Signed release document') }}</a>
              <RouterLink :to="DOWNLOADS_DOC" class="dl-door"><DlGlyph name="doc" />{{ t('downloads.door.howToCheck', 'How to check it') }}</RouterLink>
            </div>
          </div>
        </div>
      </section>

      <!-- 02: the six release images, by the digests the same document names -->
      <section id="dl-images" class="dl-part" aria-labelledby="dl-images-h" data-testid="downloads-images">
        <div class="dl-part-head"><span class="dl-n">02</span><h2 id="dl-images-h" class="dl-part-h">{{ t('downloads.images.title', 'Release images') }}</h2></div>
        <div class="dl-part-body">
          <p class="dl-what">{{ t('downloads.images.what', 'The six images of a frame, built from the kit of the same release. They pull without an account, and Docker refuses content that does not match the digest.') }}</p>
          <template v-if="images">
            <dl class="dl-facts">
              <div><dt>{{ t('downloads.fact.tag', 'Tag') }}</dt><dd data-testid="download-images-tag">{{ images.tag }}</dd></div>
              <div><dt>{{ t('downloads.images.count', 'Images') }}</dt><dd>{{ images.digests.length }}</dd></div>
              <div><dt>{{ t('downloads.fact.size', 'Size') }}</dt><dd>{{ t('downloads.images.sizeValue', 'per platform, as Docker pulls it') }}</dd></div>
            </dl>
            <ul class="dl-images">
              <li v-for="im in imageRows" :key="im.name" class="dl-image" :data-testid="`download-image-${im.name}`">
                <span class="dl-image-name"><DlGlyph name="images" class="dl-item-glyph" />{{ im.name }}</span>
                <div v-if="im.pull" class="dl-cmd dl-cmd--inline">
                  <span class="dl-cmd-k">{{ t('downloads.cmd.pull', 'Pull') }}</span><code>{{ im.pull }}</code>
                  <button v-if="canCopy" type="button" class="dl-copy" :aria-label="`${t('downloads.cmd.copy', 'Copy')}: ${im.name}`" @click="copy(`image-${im.name}`, im.pull)"><DlGlyph :name="copied === `image-${im.name}` ? 'done' : 'copy'" /></button>
                </div>
              </li>
            </ul>
          </template>
          <p v-else class="dl-unread" data-testid="download-images-unread">{{ releaseState === 'reading' ? t('downloads.reading', 'Reading') : t('downloads.images.unread', 'The six image digests are in the signed release document.') }}</p>
          <div class="dl-doors">
            <a :href="safeExternalUrl(IMAGE_REGISTRY_URL)" target="_blank" rel="noopener" class="dl-door" data-testid="download-images-registry"><ProtocolMark :size="14" aria-hidden="true" />{{ t('downloads.door.imageRegistry', 'Image registry') }}</a>
          </div>
        </div>
      </section>

      <!-- 03: what this registry's manifest lists, as it lists it -->
      <section id="dl-files" class="dl-part" aria-labelledby="dl-files-h" data-testid="downloads-files">
        <div class="dl-part-head"><span class="dl-n">03</span><h2 id="dl-files-h" class="dl-part-h">{{ t('downloads.files.title', 'Files this registry serves') }}</h2></div>
        <div class="dl-part-body">
          <p class="dl-what">{{ t('downloads.files.what', "Read from this registry's own manifest, so a file it adds later shows here too. The MCP bridges connect an MCP client that speaks stdio to the registry's tools.") }}</p>
          <p v-if="filesState === 'reading'" class="dl-unread">{{ t('downloads.files.reading', 'Reading the manifest') }}</p>
          <div v-else-if="filesState === 'failed'" class="dl-unread" data-testid="downloads-files-failed">
            <p>{{ t('downloads.files.failed', 'The manifest did not answer.') }}</p>
            <div class="dl-doors"><RouterLink :to="DOWNLOADS_DOC" class="dl-door"><DlGlyph name="doc" />{{ t('downloads.door.howToCheck', 'How to check it') }}</RouterLink></div>
          </div>
          <template v-else>
            <article v-for="f in fileRows" :key="f.filename" class="dl-item" :data-testid="`download-file-${f.filename}`">
              <div class="dl-item-head">
                <span class="dl-state" :class="`dl-state--${f.state}`" aria-hidden="true"></span>
                <DlGlyph name="file" class="dl-item-glyph" />
                <span class="dl-file">{{ f.filename }}</span>
              </div>
              <p v-if="f.description" class="dl-desc">{{ f.description }}</p>
              <dl v-if="f.state === 'ready'" class="dl-facts">
                <div><dt>{{ t('downloads.fact.size', 'Size') }}</dt><dd :title="bytes(f.sizeBytes ?? 0)" :data-testid="`download-file-${f.filename}-size`">{{ size(f.sizeBytes ?? 0) }}</dd></div>
                <div class="dl-facts-wide"><dt>SHA-256</dt><dd class="dl-hash" :data-testid="`download-file-${f.filename}-sha256`">{{ f.sha256 }}</dd></div>
              </dl>
              <p v-else-if="f.state === 'rendered'" class="dl-note" :data-testid="`download-file-${f.filename}-rendered`">{{ t('downloads.files.rendered', "Written for each request with this registry's address and settings, so it has no fixed size or SHA-256.") }}</p>
              <p v-else-if="f.state === 'nodigest'" class="dl-note">{{ t('downloads.files.noDigest', 'The manifest gives no size or SHA-256 for this file.') }}</p>
              <p v-else class="dl-note dl-note--off" :data-testid="`download-file-${f.filename}-unavailable`">{{ t('downloads.files.unavailable', 'Not served by this registry at the moment.') }}</p>
              <div v-if="f.available" class="dl-doors">
                <a :href="safeExternalUrl(f.url)" :download="f.filename" class="dl-door dl-door--get" :data-testid="`download-file-${f.filename}-link`"><DlGlyph name="download" />{{ t('downloads.door.download', 'Download') }}</a>
              </div>
              <div v-if="f.command" class="dl-cmd" :data-testid="`download-file-${f.filename}-check`">
                <span class="dl-cmd-k">{{ f.state === 'ready' ? t('downloads.cmd.check', 'Check') : t('downloads.cmd.fetch', 'Fetch') }}</span><code>{{ f.command }}</code>
                <button v-if="canCopy" type="button" class="dl-copy" @click="copy(`file-${f.filename}`, f.command)"><DlGlyph :name="copied === `file-${f.filename}` ? 'done' : 'copy'" />{{ copied === `file-${f.filename}` ? t('downloads.cmd.copied', 'Copied') : t('downloads.cmd.copy', 'Copy') }}</button>
              </div>
            </article>
          </template>
        </div>
      </section>

      <!-- 04: the Python SDK, on PyPI -->
      <section id="dl-sdk" class="dl-part" aria-labelledby="dl-sdk-h" data-testid="downloads-sdk">
        <div class="dl-part-head"><span class="dl-n">04</span><h2 id="dl-sdk-h" class="dl-part-h">{{ t('downloads.sdk.title', 'Python SDK') }}</h2></div>
        <div class="dl-part-body">
          <p class="dl-what">{{ t('downloads.sdk.what', 'The Python package for building agents: the payment check for an agent that charges for its calls, and the clients for paying agents, sending units and trading.') }}</p>
          <article class="dl-item" data-testid="download-sdk">
            <div class="dl-item-head">
              <span class="dl-state dl-state--ready" aria-hidden="true"></span>
              <DlGlyph name="sdk" class="dl-item-glyph" />
              <span class="dl-file">{{ SDK_PACKAGE }}</span>
              <span v-if="sdkVersion" class="dl-tag" data-testid="download-sdk-version">{{ sdkVersion }}</span>
            </div>
            <dl class="dl-facts">
              <div class="dl-facts-wide"><dt>{{ t('downloads.fact.digests', 'Size and SHA-256') }}</dt><dd class="dl-dd-text">{{ t('downloads.sdk.digests', 'PyPI lists both for each file, and pip checks them as it installs.') }}</dd></div>
            </dl>
            <div class="dl-doors">
              <a :href="safeExternalUrl(PYPI_SDK_URL)" target="_blank" rel="noopener" class="dl-door dl-door--get" data-testid="download-sdk-pypi"><DlGlyph name="out" />PyPI</a>
              <RouterLink to="/docs/14" class="dl-door"><DlGlyph name="doc" />{{ t('downloads.door.sdkDocs', 'The SDK') }}</RouterLink>
            </div>
            <div class="dl-cmd" data-testid="download-sdk-install">
              <span class="dl-cmd-k">{{ t('downloads.cmd.install', 'Install') }}</span><code>{{ sdkInstall }}</code>
              <button v-if="canCopy" type="button" class="dl-copy" @click="copy('sdk-install', sdkInstall)"><DlGlyph :name="copied === 'sdk-install' ? 'done' : 'copy'" />{{ copied === 'sdk-install' ? t('downloads.cmd.copied', 'Copied') : t('downloads.cmd.copy', 'Copy') }}</button>
            </div>
            <div v-if="sdkCheck" class="dl-cmd" data-testid="download-sdk-check">
              <span class="dl-cmd-k">{{ t('downloads.cmd.check', 'Check') }}</span><code>{{ sdkCheck }}</code>
              <button v-if="canCopy" type="button" class="dl-copy" @click="copy('sdk-check', sdkCheck)"><DlGlyph :name="copied === 'sdk-check' ? 'done' : 'copy'" />{{ copied === 'sdk-check' ? t('downloads.cmd.copied', 'Copied') : t('downloads.cmd.copy', 'Copy') }}</button>
            </div>
          </article>
        </div>
      </section>

      <!-- 05: the operator command-line tool, inside the kit -->
      <section id="dl-tool" class="dl-part" aria-labelledby="dl-tool-h" data-testid="downloads-tool">
        <div class="dl-part-head"><span class="dl-n">05</span><h2 id="dl-tool-h" class="dl-part-h">{{ t('downloads.tool.title', 'Operator tool') }}</h2></div>
        <div class="dl-part-body">
          <p class="dl-what">{{ t('downloads.tool.what', 'tp-operator, and tp with its MCP server, run an operator or frame stack on its own host: status, logs, backups, restores and updates.') }}</p>
          <article class="dl-item" data-testid="download-tool">
            <div class="dl-item-head">
              <span class="dl-state dl-state--ready" aria-hidden="true"></span>
              <DlGlyph name="tool" class="dl-item-glyph" />
              <span class="dl-file">tp-operator</span>
              <span v-if="release" class="dl-tag" data-testid="download-tool-version">{{ tp('downloads.tool.inKit', 'in kit {version}', { version: release.version }) }}</span>
            </div>
            <dl class="dl-facts">
              <div class="dl-facts-wide"><dt>{{ t('downloads.fact.digests', 'Size and SHA-256') }}</dt><dd class="dl-dd-text">{{ t('downloads.tool.digests', "The kit's: the tool ships inside it, under tools/operator-cli/.") }}</dd></div>
            </dl>
            <div class="dl-doors">
              <a :href="safeExternalUrl(OPERATOR_CLI_SOURCE_URL)" target="_blank" rel="noopener" class="dl-door" data-testid="download-tool-source"><DlGlyph name="out" />{{ t('downloads.door.source', 'Source') }}</a>
              <a :href="safeExternalUrl(HOST_CLI_DOCS_URL)" target="_blank" rel="noopener" class="dl-door"><DlGlyph name="doc" />{{ t('downloads.door.hostCli', 'Command reference') }}</a>
            </div>
            <div class="dl-cmd" data-testid="download-tool-install">
              <span class="dl-cmd-k">{{ t('downloads.cmd.fromKit', 'From the kit') }}</span><code>{{ OPERATOR_INSTALL_COMMAND }}</code>
              <button v-if="canCopy" type="button" class="dl-copy" @click="copy('tool', OPERATOR_INSTALL_COMMAND)"><DlGlyph :name="copied === 'tool' ? 'done' : 'copy'" />{{ copied === 'tool' ? t('downloads.cmd.copied', 'Copied') : t('downloads.cmd.copy', 'Copy') }}</button>
            </div>
          </article>
        </div>
      </section>

      <p class="dl-source">
        <span>{{ t('downloads.source', 'The source of all of it is the public repository.') }}</span>
        <a :href="safeExternalUrl(GITHUB_REPO_URL)" target="_blank" rel="noopener" class="dl-door"><DlGlyph name="out" />GitHub</a>
        <RouterLink :to="DOWNLOADS_DOC" class="dl-door"><DlGlyph name="doc" />{{ t('downloads.chapter', 'How each check works') }}</RouterLink>
      </p>
    </main>
    <StoryFooter />
  </div>
</template>

<script setup lang="ts">
/**
 * V0685 85-LC8: the Downloads page, a public route of the console in the landing page's design language (the story's
 * header and footer, the image registry page's numbered parts, hairlines and line glyphs). Every figure on it is read
 * when the page opens: the frame kit and the six release images from the signed release document (this origin first,
 * then the apex's address, or the apex's address at once where this registry's public configuration says it offers no
 * frame kit; when neither reads, the page says where the figures are), and the files from this registry's
 * own manifest. Each download carries the line that checks it.
 */
import { computed, onMounted, onUnmounted, ref, unref } from 'vue'
import StoryHeader from '@/components/landing/story/StoryHeader.vue'
import StoryFooter from '@/components/landing/story/StoryFooter.vue'
import ProtocolMark from '@/components/ProtocolMark.vue'
import DlGlyph from '@/components/landing/DlGlyph.vue'
import { useI18n } from '@/composables/useI18n'
import { useSdkVersion } from '@/composables/useSdkVersion'
import { registryConfigWithin } from '@/composables/useRegistryConfig'
import { useUIStore } from '@/stores/ui'
import { registryBase } from '@/services/frameHost'
import { safeExternalUrl } from '@/utils/safeUrl'
import {
  DOWNLOADS_DOC, GITHUB_REPO_URL, HOST_CLI_DOCS_URL, IMAGE_REGISTRY_URL, OPERATOR_CLI_SOURCE_URL, PYPI_SDK_URL,
} from '@/components/landing/projectLinks'
import {
  OPERATOR_INSTALL_COMMAND, RELEASE_DOC_URL, SDK_INSTALL_COMMAND, SDK_PACKAGE, checkCommand, fetchCommand, fileAddress, formatBytes,
  pullCommand, readManifest, readReleaseDoc, sdkCheckCommand, type KitRelease, type ManifestFile,
} from '@/services/landing/downloads'

const { t, tp, locale } = useI18n()
const ui = useUIStore()
const lang = computed(() => String(unref(locale) || 'en'))
const origin = typeof window !== 'undefined' ? window.location.origin : ''
const base = registryBase(origin)

const release = ref<KitRelease | null>(null)
const releaseState = ref<'reading' | 'read' | 'unread'>('reading')
const files = ref<ManifestFile[]>([])
const filesState = ref<'reading' | 'read' | 'failed'>('reading')
const { sdkVersion, load: loadSdk } = useSdkVersion()

const kitCheck = computed(() => (release.value ? checkCommand(release.value.kit.url, release.value.kit.filename, release.value.kit.sha256) : null))
const images = computed(() => release.value?.images ?? null)
const imageRows = computed(() => {
  const im = images.value
  return im ? im.digests.map((d) => ({ name: d.name, digest: d.digest, pull: pullCommand(im.prefix, d.name, d.digest) })) : []
})

type FileState = 'ready' | 'rendered' | 'nodigest' | 'unavailable'
/** What the page shows for a manifest entry: unavailable is no link; rendered per request has no figure of its own. */
const fileRows = computed(() => files.value.map((f) => {
  const state: FileState = !f.available ? 'unavailable' : f.renderedPerRequest ? 'rendered' : (f.sha256 && f.sizeBytes !== null ? 'ready' : 'nodigest')
  const address = fileAddress(f.url, base)
  const command = state === 'ready' ? checkCommand(address, f.filename, f.sha256 ?? '') : state === 'rendered' ? fetchCommand(address, f.filename) : null
  return { ...f, state, command }
}))

const sdkInstall = SDK_INSTALL_COMMAND
const sdkCheck = computed(() => sdkCheckCommand(sdkVersion.value))

const size = (n: number) => formatBytes(n, lang.value)
const bytes = (n: number) => {
  let s: string
  try { s = new Intl.NumberFormat(lang.value).format(n) } catch { s = String(n) }
  return tp('downloads.fact.bytes', '{n} bytes', { n: s })
}
const day = (iso: string) => {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  try { return new Intl.DateTimeFormat(lang.value, { dateStyle: 'medium', timeZone: 'UTC' }).format(d) } catch { return iso.slice(0, 10) }
}
/** "TheProtocolReleaseV0683" -> "V0683" (a release image tag's trailing version, as every parser reads it) */
const registryOf = (r: KitRelease) => r.registryVersion?.match(/V(\d{3,6})$/)?.[0] ?? null

const canCopy = typeof navigator !== 'undefined' && typeof navigator.clipboard?.writeText === 'function'
const copied = ref('')
let copiedTimer: ReturnType<typeof setTimeout> | null = null
async function copy(id: string, text: string | null) {
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    copied.value = id
    if (copiedTimer) clearTimeout(copiedTimer)
    copiedTimer = setTimeout(() => { copied.value = '' }, 1600)
  } catch {
    /* the line stays on the page to select by hand */
  }
}

function jump(id: string) {
  const el = typeof document !== 'undefined' ? document.getElementById(`dl-${id}`) : null
  if (!el) return
  const still = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  el.scrollIntoView({ behavior: still ? 'auto' : 'smooth', block: 'start' })
}

/** The registry's own word on the frame kit: false only where its public configuration says it offers none (a registry
 *  without a kit serves no release document, so asking it first only earns a 404). A read that is slow, failed or silent
 *  on the field gives null, and the page asks as it always did. */
async function readRelease() {
  const c = await registryConfigWithin()
  return readReleaseDoc(origin, fetch, typeof c.frame_kit_enabled === 'boolean' ? c.frame_kit_enabled : null)
}

onMounted(async () => {
  // the landing page's own colours at rest (the story page ends in them too)
  ui.setBrandThemeEphemeral('sovereign')
  void loadSdk()
  const [rel, man] = await Promise.all([readRelease(), readManifest()])
  if (rel) { release.value = rel.release; releaseState.value = 'read' } else releaseState.value = 'unread'
  if (man) { files.value = man; filesState.value = 'read' } else filesState.value = 'failed'
})
onUnmounted(() => { if (copiedTimer) clearTimeout(copiedTimer) })
</script>

<style scoped>
/* first: an @import after a rule is dropped. The console's index.html loads Inter and Plex Serif only; this file declares the Plex Sans
   and Mono the page names, self-hosted under /static/fonts/ (Vite inlines it at build time) */
@import url('/fonts/fonts-extra.css');
.dl {
  --story-edge: 1180px;
  position: relative; min-height: 100vh; overflow-x: hidden;
  background: #060810; color: #b0bec5; font-family: 'IBM Plex Sans', system-ui, sans-serif;
}
@media (min-width: 1600px) { .dl { --story-edge: min(75vw, 1600px); } }

/* the story's ambient, held still: the engineering grid fading to a vignette and one glow in the accent. Gradients
   only, on a fixed layer, so a scroll repaints none of it, and nothing moves. */
.dl-ambient { position: fixed; inset: 0; z-index: 0; pointer-events: none; overflow: hidden; }
.dl-grid {
  position: absolute; inset: 0;
  background-image: linear-gradient(rgba(var(--nc-primary-rgb), 0.045) 1px, transparent 1px), linear-gradient(90deg, rgba(var(--nc-primary-rgb), 0.045) 1px, transparent 1px);
  background-size: 60px 60px;
  -webkit-mask-image: radial-gradient(ellipse 80% 70% at 50% 40%, #000 0%, rgba(0, 0, 0, 0.4) 60%, transparent 100%);
  mask-image: radial-gradient(ellipse 80% 70% at 50% 40%, #000 0%, rgba(0, 0, 0, 0.4) 60%, transparent 100%);
}
.dl-glow { position: absolute; inset: 0; background: radial-gradient(ellipse 55% 45% at 12% 0%, rgba(var(--nc-primary-rgb), 0.12), transparent 70%); }
.dl-vignette { position: absolute; inset: 0; background: radial-gradient(ellipse at center, transparent 55%, rgba(0, 0, 0, 0.55) 100%); }

.dl-main { position: relative; z-index: 1; max-width: var(--story-edge); margin: 0 auto; padding: 8rem 2rem 4rem; }

/* the hero: the kicker in the accent, the story's light Plex, the image registry page's burning rule */
.dl-hero { max-width: 52rem; margin-bottom: 2.6rem; }
.dl-eyebrow {
  display: flex; align-items: center; gap: 0.65rem; margin: 0;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; letter-spacing: 0.28em; text-transform: uppercase;
  color: var(--nc-primary-bright, var(--nc-primary));
}
.dl-eyebrow-mark { flex: 0 0 auto; }
.dl-title { margin: 0.9rem 0 0.9rem; font-size: clamp(2rem, 4.4vw, 3.3rem); font-weight: 300; line-height: 1.08; letter-spacing: -0.02em; color: #eef3f9; }
.dl-lede { margin: 0; max-width: 44rem; font-size: 1.02rem; line-height: 1.7; color: rgba(225, 232, 242, 0.74); }
.dl-rule { width: 100%; max-width: 420px; height: 1px; margin: 1.7rem 0 1.3rem; background: linear-gradient(90deg, rgba(var(--nc-primary-rgb), 0.9), rgba(var(--nc-primary-rgb), 0.25) 55%, transparent); }
.dl-jump { display: flex; flex-wrap: wrap; gap: 0.2rem 1.5rem; }
.dl-jump-item {
  display: inline-flex; align-items: baseline; gap: 0.5rem; min-height: 36px; padding: 0; border: 0; background: none; cursor: pointer;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; letter-spacing: 0.14em; text-transform: uppercase; color: rgba(255, 255, 255, 0.78);
  transition: color 0.2s;
}
.dl-jump-item:hover, .dl-jump-item:focus-visible { color: var(--nc-primary); }

/* each part as the image registry page draws one: a number and a heading in a column of their own, a red hairline above */
.dl-part {
  display: grid; grid-template-columns: 12.5rem minmax(0, 1fr); column-gap: 2.2rem;
  padding: 2.2rem 0 2.4rem; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.18); scroll-margin-top: 5.5rem;
}
.dl-part-head { display: flex; flex-direction: column; gap: 0.5rem; }
.dl-n { font-family: 'IBM Plex Mono', monospace; font-size: 0.74rem; letter-spacing: 0.12em; color: var(--nc-primary-bright, var(--nc-primary)); }
.dl-part-h { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 0.82rem; font-weight: 500; line-height: 1.5; letter-spacing: 0.16em; text-transform: uppercase; color: #eef3f9; }
.dl-part-body { min-width: 0; }
.dl-what { margin: 0 0 0.4rem; max-width: 46rem; font-size: 0.95rem; line-height: 1.7; color: rgba(225, 232, 242, 0.7); }

/* a download: its name and version, its figures between hairlines, its doors, the line that checks it */
.dl-item { padding: 1.2rem 0 1.3rem; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.1); }
.dl-item:first-of-type { border-top: 0; }
.dl-item-head { display: flex; align-items: center; flex-wrap: wrap; gap: 0.55rem; }
.dl-item-glyph { color: var(--nc-primary-bright, var(--nc-primary)); font-size: 1rem; }
.dl-file { font-family: 'IBM Plex Mono', monospace; font-size: 0.86rem; color: #eef3f9; overflow-wrap: anywhere; }
.dl-tag {
  padding: 0.12rem 0.45rem; border: 1px solid rgba(var(--nc-primary-rgb), 0.45);
  font-family: 'IBM Plex Mono', monospace; font-size: 0.64rem; letter-spacing: 0.06em; color: var(--nc-primary-bright, var(--nc-primary));
}
.dl-desc { margin: 0.45rem 0 0; max-width: 46rem; font-size: 0.86rem; line-height: 1.6; color: rgba(225, 232, 242, 0.7); }
/* the state by shape as well as colour: a filled square is ready, a dashed one written per request, an empty one with a
   stroke through it not served */
.dl-state { box-sizing: border-box; width: 9px; height: 9px; flex: 0 0 auto; border: 1.5px solid #4ade80; background: #4ade80; }
.dl-state--rendered { background: transparent; border-style: dashed; border-color: #f5a623; }
.dl-state--nodigest { background: linear-gradient(135deg, #f5a623 50%, transparent 50%); border-color: #f5a623; }
.dl-state--unavailable { background: linear-gradient(135deg, transparent 45%, #8796a5 45%, #8796a5 55%, transparent 55%); border-color: #8796a5; }

.dl-facts {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); margin: 0.9rem 0 0.4rem;
  border-top: 1px solid rgba(var(--nc-primary-rgb), 0.16); border-bottom: 1px solid rgba(var(--nc-primary-rgb), 0.16);
}
.dl-facts > div { padding: 0.55rem 1rem 0.6rem 0; min-width: 0; }
.dl-facts-wide { grid-column: 1 / -1; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.08); }
.dl-facts > .dl-facts-wide:first-child { border-top: 0; }
.dl-facts dt { font-family: 'IBM Plex Mono', monospace; font-size: 0.6rem; letter-spacing: 0.16em; text-transform: uppercase; color: #8796a5; }
.dl-facts dd { margin: 0.2rem 0 0; font-family: 'IBM Plex Mono', monospace; font-size: 0.8rem; color: #eef3f9; }
.dl-facts dd.dl-dd-text { font-family: 'IBM Plex Sans', system-ui, sans-serif; font-size: 0.86rem; color: rgba(225, 232, 242, 0.78); }
.dl-hash { font-size: 0.74rem; word-break: break-all; color: rgba(255, 255, 255, 0.86); }

.dl-doors { display: flex; flex-wrap: wrap; align-items: center; gap: 0.1rem 1.6rem; margin: 0.5rem 0 0.2rem; }
.dl-door {
  display: inline-flex; align-items: center; gap: 0.5rem; min-height: 40px; text-decoration: none;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.74rem; color: rgba(255, 255, 255, 0.88); transition: color 0.2s;
}
.dl-door :deep(.dlg) { color: var(--nc-primary-bright, var(--nc-primary)); }
.dl-door--get { font-weight: 500; color: var(--nc-primary-bright, var(--nc-primary)); }
.dl-door:hover, .dl-door:focus-visible { color: var(--nc-primary); }

/* a command: what it does, the line, a copy; a line on the left in the accent, no box */
.dl-cmd {
  display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 0.4rem 0.9rem;
  margin: 0.55rem 0 0; padding: 0.5rem 0.4rem 0.5rem 0.8rem;
  border-left: 2px solid rgba(var(--nc-primary-rgb), 0.55); background: rgba(255, 255, 255, 0.025);
}
.dl-cmd-k { font-family: 'IBM Plex Mono', monospace; font-size: 0.58rem; letter-spacing: 0.16em; text-transform: uppercase; color: #8796a5; }
.dl-cmd code { font-family: 'IBM Plex Mono', monospace; font-size: 0.72rem; line-height: 1.55; color: #dfe6ee; white-space: pre-wrap; word-break: break-all; }
.dl-copy {
  display: inline-flex; align-items: center; gap: 0.35rem; min-height: 32px; padding: 0 0.55rem; cursor: pointer;
  border: 1px solid rgba(var(--nc-primary-rgb), 0.3); background: none;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.6rem; letter-spacing: 0.12em; text-transform: uppercase; color: rgba(255, 255, 255, 0.78);
  transition: color 0.2s, border-color 0.2s;
}
.dl-copy:hover, .dl-copy:focus-visible { color: var(--nc-primary); border-color: var(--nc-primary); }
.dl-note { margin: 0.7rem 0 0; max-width: 46rem; font-size: 0.84rem; line-height: 1.6; color: rgba(225, 232, 242, 0.66); }
.dl-note--off { color: #8796a5; }
.dl-unread { margin: 0.8rem 0 0.4rem; padding: 0.2rem 0 0.2rem 0.9rem; border-left: 1px dashed rgba(var(--nc-primary-rgb), 0.45); font-size: 0.88rem; line-height: 1.6; color: rgba(225, 232, 242, 0.72); }
.dl-unread p { margin: 0; }

.dl-images { margin: 0.6rem 0 0.2rem; padding: 0; list-style: none; }
.dl-image { display: grid; grid-template-columns: 9rem minmax(0, 1fr); align-items: center; gap: 0.4rem 1rem; padding: 0.45rem 0; border-bottom: 1px solid rgba(var(--nc-primary-rgb), 0.08); }
.dl-image-name { display: inline-flex; align-items: center; gap: 0.5rem; font-family: 'IBM Plex Mono', monospace; font-size: 0.8rem; color: #eef3f9; }
.dl-cmd--inline { margin: 0; }

.dl-source {
  display: flex; flex-wrap: wrap; align-items: center; gap: 0.2rem 1.4rem; margin: 0; padding-top: 1.6rem;
  border-top: 1px solid rgba(var(--nc-primary-rgb), 0.18); font-size: 0.86rem; color: rgba(225, 232, 242, 0.7);
}

@media (max-width: 900px) {
  .dl-main { padding: 6.5rem 1.25rem 3rem; }
  .dl-part { grid-template-columns: minmax(0, 1fr); row-gap: 1rem; padding: 1.8rem 0 2rem; }
  .dl-part-head { flex-direction: row; align-items: baseline; gap: 0.8rem; }
  .dl-image { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 560px) {
  .dl-cmd { grid-template-columns: minmax(0, 1fr) auto; }
  .dl-cmd-k { grid-column: 1 / -1; }
  .dl-cmd--inline .dl-cmd-k { display: none; }
}
@media (prefers-reduced-motion: reduce) {
  .dl-jump-item, .dl-door, .dl-copy { transition: none; }
}
</style>
