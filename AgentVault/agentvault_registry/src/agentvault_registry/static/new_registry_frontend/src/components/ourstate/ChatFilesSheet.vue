<!--
  V0690 90-CT (C13): all files of a thread in one list: name, who, when, size, a next page (GET .../files). Newest first.
  The list holds the files of the lines this seat may read, no others. A file is fetched only when it is pressed, by the
  viewer's own authenticated read, as the card in the thread does it. A failed read says so, never an empty list.
-->
<template>
  <div class="ost-sheet-veil" @click.self="emit('close')">
    <div class="ost-sheet cfs" role="dialog" aria-modal="true" :aria-label="t('ourstate.files.title', 'Files')"
         data-testid="ost-files-sheet">
      <h3>{{ t('ourstate.files.title', 'Files') }}<small v-if="title">{{ title }}</small></h3>
      <ReadFailedNotice v-if="failed" dense :retry="load" data-testid="cfs-failed"
                        :text="t('ourstate.files.failed', 'The files of this thread could not be read just now.')" />
      <p v-else-if="!files" class="cfs-muted">{{ t('common.loading', 'Loading…') }}</p>
      <p v-else-if="!files.length && !nextBefore" class="cfs-muted" data-testid="cfs-none">
        {{ t('ourstate.files.none', 'No files in this thread yet.') }}</p>
      <template v-else>
        <ul class="cfs-list">
          <li v-for="f in files" :key="f.message_id" class="cfs-item" data-testid="cfs-file">
            <button type="button" class="cfs-row" data-testid="cfs-get" :disabled="busy === f.message_id" @click="save(f)">
              <Icon name="mdi:file-document" class="cfs-ic" />
              <span class="cfs-tx">
                <span class="cfs-name">{{ f.name }}</span>
                <span class="cfs-meta">
                  <span v-if="f.sender_name">{{ f.sender_name }}</span>
                  <time v-if="f.created_at" :datetime="f.created_at" :title="timeTitle(f.created_at, appLocale())">{{ when(f.created_at) }}</time>
                  <span v-if="f.bytes != null">{{ humanSize(f.bytes) }}</span>
                </span>
              </span>
              <Icon name="mdi:download" class="cfs-dl" />
            </button>
            <p v-if="errors[f.message_id]" class="cfs-err" data-testid="cfs-get-failed">{{ errors[f.message_id] }}</p>
          </li>
        </ul>
        <p v-if="moreFailed" class="cfs-err" data-testid="cfs-more-failed">
          {{ t('ourstate.files.moreFailed', 'Older files could not be read just now.') }}</p>
        <button v-if="nextBefore" type="button" class="ost-btn cfs-more" data-testid="cfs-more" :disabled="moreBusy" @click="more">
          {{ t('ourstate.files.more', 'Show older files') }}</button>
      </template>
      <div class="ost-sheet-btns">
        <button class="ost-btn" data-testid="cfs-close" @click="emit('close')">{{ t('common.close', 'Close') }}</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { useI18n } from '@/composables/useI18n'
import { chatApi } from '@/services/api/chat'
import { apiClient } from '@/services/api/client'
import { appLocale } from '@/services/appLocale'
import { humanSize } from '@/services/chat/attachments'
import { timeLabel, timeTitle } from '@/services/chat/messageText'

interface ThreadFile {
  attachment_id: string; name: string; mime?: string | null; bytes?: number | null; seq: number; message_id: string
  created_at: string | null; sender_name?: string | null
}

const props = withDefaults(defineProps<{ token: string; conversationId: string; title?: string }>(), { title: '' })
const emit = defineEmits<{ (e: 'close'): void }>()
const { t } = useI18n()

const files = ref<ThreadFile[] | null>(null)
const nextBefore = ref<number | null>(null)
const failed = ref(false)
const moreFailed = ref(false)
const moreBusy = ref(false)
const busy = ref('')
const errors = reactive<Record<string, string>>({})
const when = (iso: string) => timeLabel(iso, Date.now(), appLocale())

async function load() {
  failed.value = false
  try {
    const r = await chatApi.threadFiles(props.token, props.conversationId, undefined)
    files.value = r.files ?? []
    nextBefore.value = r.next_before ?? null
  } catch { failed.value = true }
}
onMounted(load)

async function more() {
  if (moreBusy.value || !nextBefore.value) return
  moreBusy.value = true; moreFailed.value = false
  try {
    const r = await chatApi.threadFiles(props.token, props.conversationId, nextBefore.value)
    files.value = [...(files.value ?? []), ...(r.files ?? [])]
    nextBefore.value = r.next_before ?? null
  } catch { moreFailed.value = true } finally { moreBusy.value = false }
}

async function save(f: ThreadFile) {
  if (busy.value) return
  busy.value = f.message_id; delete errors[f.message_id]
  try {
    const r = await apiClient.get(`/chat/attachments/${f.attachment_id}`, { responseType: 'blob' })
    const url = URL.createObjectURL(r.data as Blob)
    const a = document.createElement('a')
    a.href = url; a.download = f.name
    document.body.appendChild(a); a.click(); a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 4000)
  } catch (e: any) {
    // 410 is an answer: the file was removed. 409: a room that keeps its files on its host.
    errors[f.message_id] = e?.response?.status === 410
      ? t('ourstate.card.mediaGone', 'This file was removed.')
      : (e?.response?.status === 409
          ? t('ourstate.card.mediaOnHost', 'This room keeps its files on its host: they are not copied to this registry.')
          : t('common.error', 'Something went wrong'))
  } finally { busy.value = '' }
}
</script>

<style scoped>
/* the chat's sheet, as the thread draws its own (its scoped rules do not reach a child component) */
.ost-sheet-veil { position: fixed; inset: 0; background: rgba(0,0,0,.5); display: flex; align-items: flex-end; justify-content: center; z-index: 60; }
.ost-sheet { width: 100%; max-width: 480px; max-height: 82vh; overflow-y: auto; background: var(--surface-1, #16181d); border-radius: 16px 16px 0 0;
  padding: 16px 16px calc(16px + env(safe-area-inset-bottom)); display: flex; flex-direction: column; gap: 10px; }
@media (min-width: 900px) {
  .ost-sheet-veil { align-items: center; padding: 32px; z-index: 10500; }
  .ost-sheet { max-width: 620px; max-height: min(80vh, 760px); border-radius: 16px; padding-bottom: 18px;
               border: 1px solid var(--border-color, rgba(128,128,128,.25)); box-shadow: 0 24px 64px rgba(0,0,0,.55); }
}
.ost-sheet-btns { display: flex; gap: 8px; justify-content: flex-end; }
.ost-btn { min-height: 44px; padding: 0 18px; border-radius: 10px; border: 1px solid var(--border-color, rgba(128,128,128,.3)); background: none;
  color: inherit; font-weight: 600; cursor: pointer; }
.ost-btn:disabled { opacity: .4; cursor: not-allowed; }
.cfs h3 { margin: 0; font-weight: 400; }
.cfs h3 small { display: block; margin-top: 3px; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .6rem;
  letter-spacing: .15em; text-transform: uppercase; color: #8b96a5; }
.cfs-muted { margin: 0; font-size: .85rem; color: #8b96a5; }
.cfs-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.cfs-item { border-bottom: 1px solid var(--nc-border-subtle, #232833); }
.cfs-item:last-child { border-bottom: 0; }
.cfs-row { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 56px; padding: 8px 2px; border: 0; background: none;
  color: inherit; font: inherit; text-align: left; cursor: pointer; }
.cfs-row:disabled { opacity: .5; cursor: progress; }
.cfs-ic { flex: none; font-size: 1.4rem; color: #8b96a5; }
.cfs-dl { flex: none; font-size: 1.1rem; color: var(--nc-primary, #00d2d2); }
.cfs-tx { flex: 1; display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.cfs-name { font-size: .95rem; overflow-wrap: anywhere; }
.cfs-meta { display: flex; flex-wrap: wrap; column-gap: 10px; font-size: .76rem; color: #8b96a5; font-variant-numeric: tabular-nums; }
.cfs-err { margin: 0 0 8px; font-size: .8rem; color: var(--warning-color, #f59e0b); }
.cfs-more { align-self: center; }
</style>
