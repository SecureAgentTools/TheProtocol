<!-- V0691 91-OL: an organization's mark as its look shows it: the logo this registry hosts (or the placeholder), with the organization's colour as a line
     beside it. The colour is only ever this line, never the colour of a text or behind one; a colour that cannot be seen on the console's ground never
     reaches here (services/orgLook.ts). -->
<template>
  <span class="olm" :class="'olm--' + size" data-testid="org-look-mark">
    <span v-if="color" class="olm__line" :style="{ backgroundColor: color }" data-testid="org-look-line" aria-hidden="true" />
    <span class="olm__logo">
      <img v-if="logo && !broken" :src="logo" alt="" loading="lazy" referrerpolicy="no-referrer" @error="broken = true" />
      <span v-else aria-hidden="true">◈</span>
    </span>
  </span>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'

const props = withDefaults(defineProps<{ logo?: string | null; color?: string | null; size?: 'lg' | 'sm' }>(), { logo: null, color: null, size: 'sm' })
const broken = ref(false)
watch(() => props.logo, () => { broken.value = false })
</script>

<style scoped>
.olm { display: inline-flex; gap: 6px; flex: 0 0 auto; align-self: flex-start; }
.olm__line { width: 3px; border-radius: 2px; }
.olm__logo { width: 40px; height: 40px; border-radius: 10px; overflow: hidden; display: flex; align-items: center; justify-content: center;
  background: rgba(128, 128, 128, .1); }
.olm__logo img { width: 100%; height: 100%; object-fit: cover; display: block; }
.olm--lg .olm__line { width: 4px; }
.olm--lg .olm__logo { width: 72px; height: 72px; border-radius: 14px; font-size: 1.6rem; }
@media (max-width: 600px) { .olm--lg .olm__logo { width: 56px; height: 56px; border-radius: 12px; } }
</style>
