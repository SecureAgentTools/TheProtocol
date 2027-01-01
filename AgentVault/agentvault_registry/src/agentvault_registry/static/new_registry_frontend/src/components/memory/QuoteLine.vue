<!-- V0692 92-M4: a line of a room, shown beside a mark or as a proposal's reason: its words, who said them, where and when. -->
<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'
import type { Line } from '@/services/api/memory'
import { day } from '@/services/memory/words'

defineProps<{ line: Line; warn?: boolean }>()
const { tp } = useI18n()
</script>

<template>
  <div class="mm-quote" :class="{ warn }" data-testid="memory-quote">"{{ line.words }}{{ line.cut ? '…' : '' }}"<span>{{
    line.room ? tp('memory.line.inRoom', '{who}, in the room {room}, {date}', { who: line.by, room: line.room, date: day(line.at) })
      : tp('memory.line.said', '{who}, {date}', { who: line.by, date: day(line.at) }) }}</span></div>
</template>
