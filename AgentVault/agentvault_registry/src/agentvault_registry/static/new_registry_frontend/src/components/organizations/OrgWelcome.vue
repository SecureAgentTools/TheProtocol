<!-- V0691 91-OL: the welcome at the head of an organization's page, read by its members alone (the registry sends it only to them). Folded after six
     lines, so a long one never pushes the work down; plain text, line breaks kept, nothing becomes a link. -->
<template>
  <div v-if="text" ref="box" class="owl" data-testid="org-look-welcome">
    <span class="owl__who">{{ t('orgLook.membersOnly', 'members only') }}</span>
    <h3 class="owl__head">{{ t('orgLook.welcome', 'Welcome') }}</h3>
    <p class="owl__txt" :class="{ 'owl__txt--fold': !open }" data-folds data-testid="org-look-welcome-text">{{ text }}</p>
    <button v-if="cut" type="button" class="owl__more" :aria-expanded="open ? 'true' : 'false'" data-testid="org-look-welcome-more" @click="open = !open">
      {{ open ? t('orgLook.less', 'show less') : t('orgLook.more', 'show more') }}
    </button>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { useCutText } from '@/composables/useCutText'

const props = withDefaults(defineProps<{ text?: string | null }>(), { text: null })
const { t } = useI18n()
const open = ref(false)
const box = ref<HTMLElement | null>(null)
const { cut } = useCutText(box, open, () => props.text)
</script>

<style scoped>
.owl { margin-top: 16px; border: 1px solid rgba(148, 163, 184, .22); border-radius: 8px; padding: 12px 14px; background: rgba(255, 255, 255, .02); }
.owl__who { float: right; font-size: .66rem; color: #9fb3c8; }
.owl__head { margin: 0 0 4px; font-size: .68rem; letter-spacing: .08em; text-transform: uppercase; color: #9fb3c8; font-weight: 600; }
.owl__txt { margin: 0; white-space: pre-line; overflow-wrap: anywhere; font-size: .86rem; color: #cbd5e1; }
.owl__txt--fold { display: -webkit-box; -webkit-line-clamp: 6; -webkit-box-orient: vertical; overflow: hidden; }
.owl__more { margin-top: 4px; font-size: .72rem; color: var(--nc-primary, #4fd8c4); background: none; border: 0; padding: 0; cursor: pointer; }
.owl__more:focus-visible { outline: 2px solid var(--nc-primary, #4fd8c4); outline-offset: 2px; }
</style>
