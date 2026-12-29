<!--
  V0690 90-CT (C19): the pictures the support desk sends with a reply. Chosen here, uploaded when the reply is sent
  (POST /admin/support/tickets/{id}/pictures), then named in that reply. Pictures only, at most five, 5 MB each; the
  registry judges again.
-->
<template>
  <div class="dp">
    <input ref="input" type="file" multiple class="dp-file" data-testid="dp-file" :accept="PICTURE_ACCEPT" tabindex="-1"
           aria-hidden="true" @change="picked" />
    <button type="button" class="dp-attach" data-testid="dp-attach" :disabled="disabled" @click="input?.click()">
      <Icon name="mdi:paperclip" /> {{ t('ourstate.support.attachPicture', 'Attach a picture') }}
    </button>
    <span v-for="f in files" :key="f.id" class="dp-chip" data-testid="dp-chip">
      <Icon name="mdi:file-document" /> <span class="dp-name">{{ f.file.name }}</span>
      <button type="button" class="dp-x" :disabled="disabled" :aria-label="tp('ourstate.thread.unstage', 'Remove {name}', { name: f.file.name })"
              @click="remove(f.id)"><Icon name="mdi:close" /></button>
    </span>
    <p v-if="note" class="dp-note" data-testid="dp-note">{{ note }}</p>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import { useI18n } from '@/composables/useI18n'
import { apiClient } from '@/services/api/client'
import { MAX_FILE_BYTES, MAX_STAGED, PICTURE_ACCEPT, classify, humanSize } from '@/services/chat/attachments'

const props = withDefaults(defineProps<{ ticketId: number; disabled?: boolean }>(), { disabled: false })
const emit = defineEmits<{ (e: 'count', n: number): void }>()
const { t, tp } = useI18n()

const input = ref<HTMLInputElement | null>(null)
const files = ref<Array<{ id: number; file: File }>>([])
const note = ref('')
let next = 0

function picked(e: Event) {
  const el = e.target as HTMLInputElement
  const notes: string[] = []
  for (const f of Array.from(el.files || [])) {
    const name = f.name || 'picture'
    const v = classify({ name: f.name, type: f.type, size: f.size }, files.value.length)
    if (v.ok && v.kind === 'image') { files.value.push({ id: ++next, file: new File([f], name, { type: v.mime }) }); continue }
    const why = v.ok ? 'type' : v.reason
    notes.push(why === 'empty' ? tp('ourstate.thread.attachEmpty', '{name} is empty.', { name })
      : why === 'too_big' ? tp('ourstate.thread.attachTooBig', '{name} is over {max}.', { name, max: humanSize(MAX_FILE_BYTES) })
        : why === 'too_many' ? tp('ourstate.thread.attachTooMany', '{n} files at most, in one message.', { n: MAX_STAGED })
          : tp('ourstate.support.picturesOnly', '{name}: a support thread takes pictures only.', { name }))
  }
  note.value = notes.join(' ')
  el.value = ''
}
function remove(id: number) { files.value = files.value.filter((f) => f.id !== id) }
function clear() { files.value = []; note.value = '' }

/** Upload every chosen picture and give back their ids, in order. A failure throws: the reply is then not sent. */
async function upload(): Promise<string[]> {
  const ids: string[] = []
  for (const f of files.value) {
    const form = new FormData()
    form.append('file', f.file)
    // admin-guarded: only the desk mounts this: the admin chat desk's own route, and Support while the reply is the desk's (replyAsDesk)
    const r = await apiClient.post(`/admin/support/tickets/${props.ticketId}/pictures`, form)
    ids.push(r.data.attachment_id)
  }
  return ids
}

watch(() => files.value.length, (n) => emit('count', n), { immediate: true })   // a fresh picker counts none
watch(() => props.ticketId, clear)
defineExpose({ upload, clear })
</script>

<style scoped>
.dp { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.dp-file { display: none; }
.dp-attach { display: inline-flex; align-items: center; gap: 6px; min-height: 36px; padding: 0 12px; border-radius: 8px;
  border: 1px solid var(--border-color, rgba(128,128,128,.35)); background: none; color: inherit; font: inherit; font-size: .85rem; cursor: pointer; }
.dp-attach:disabled { opacity: .5; cursor: progress; }
.dp-chip { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; padding: 4px 6px 4px 10px; border-radius: 8px;
  border: 1px solid var(--border-color, rgba(128,128,128,.35)); font-size: .82rem; }
.dp-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 16rem; }
.dp-x { display: inline-grid; place-items: center; min-width: 28px; min-height: 28px; border: 0; background: none; color: inherit; cursor: pointer; }
.dp-note { flex-basis: 100%; margin: 0; font-size: .8rem; color: var(--warning-color, #f59e0b); }
</style>
