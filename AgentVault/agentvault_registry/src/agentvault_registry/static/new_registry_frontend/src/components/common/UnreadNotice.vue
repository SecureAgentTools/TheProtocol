<!--
  UnreadNotice.vue: a status answer that names what it could not read ("unread", order 89-AM) says so on the page, in the
  reader's language. The numbers of those parts come as null and show as a dash; without this line a dash says nothing.

  Usage: <UnreadNotice :unread="status?.unread" :retry="load" />   (renders nothing when everything was read)
-->
<template>
  <ReadFailedNotice v-if="places.length" :text="text" :retry="retry" dense data-testid="unread-notice" />
</template>

<script setup lang="ts">
import { computed } from 'vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { useI18n } from '@/composables/useI18n'

const props = withDefaults(defineProps<{
  /** the places named by one or more answers; repeats are shown once */
  unread?: string[] | null
  retry?: () => unknown
}>(), { unread: null, retry: undefined })

const { t } = useI18n()

const places = computed(() => [...new Set(props.unread ?? [])])
const text = computed(() => t('common.readFailed.sources', {
  places: places.value.map((p) => t(`common.readFailed.place.${p}`)).join(', '),
}))
</script>
