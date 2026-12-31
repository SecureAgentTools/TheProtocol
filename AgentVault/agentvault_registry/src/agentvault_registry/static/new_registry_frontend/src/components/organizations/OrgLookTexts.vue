<!-- V0691 91-OL: the two public texts of an organization's look, "Who we are" and "Work with us", side by side (one above the other on a phone). Each is
     folded after three lines, and ONE "show more" unfolds both. Plain text: line breaks are kept, nothing becomes a link, no markup. -->
<template>
  <div v-if="about || workWithUs" ref="box" class="olt" data-testid="org-look-texts">
    <div class="olt__two">
      <div v-if="about" class="olt__part">
        <h4 class="olt__head">{{ t('orgLook.about', 'Who we are') }}</h4>
        <p class="olt__txt" :class="{ 'olt__txt--fold': !open }" data-folds data-testid="org-look-about">{{ about }}</p>
      </div>
      <div v-if="workWithUs" class="olt__part">
        <h4 class="olt__head">{{ t('orgLook.workWithUs', 'Work with us') }}</h4>
        <p class="olt__txt" :class="{ 'olt__txt--fold': !open }" data-folds data-testid="org-look-work">{{ workWithUs }}</p>
      </div>
    </div>
    <button v-if="cut" type="button" class="olt__more" :aria-expanded="open ? 'true' : 'false'" data-testid="org-look-more" @click="open = !open">
      {{ open ? t('orgLook.less', 'show less') : t('orgLook.more', 'show more') }}
    </button>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { useCutText } from '@/composables/useCutText'

const props = withDefaults(defineProps<{ about?: string | null; workWithUs?: string | null }>(), { about: null, workWithUs: null })
const { t } = useI18n()
const open = ref(false)
const box = ref<HTMLElement | null>(null)
const { cut } = useCutText(box, open, () => [props.about, props.workWithUs])
</script>

<style scoped>
.olt { margin-top: 8px; display: grid; gap: 4px; }
.olt__two { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; }
.olt__part { min-width: 0; }
.olt__head { margin: 0 0 4px; font-size: .62rem; letter-spacing: .08em; text-transform: uppercase; color: #9fb3c8; font-weight: 600; }
.olt__txt { margin: 0; white-space: pre-line; overflow-wrap: anywhere; font-size: .76rem; color: #cbd5e1; }
.olt__txt--fold { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.olt__more { justify-self: start; font-size: .72rem; color: var(--nc-primary, #4fd8c4); background: none; border: 0; padding: 0; cursor: pointer; }
.olt__more:focus-visible { outline: 2px solid var(--nc-primary, #4fd8c4); outline-offset: 2px; }
@media (max-width: 600px) { .olt__two { grid-template-columns: 1fr; } }
</style>
