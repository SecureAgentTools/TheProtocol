<template>
  <!-- V0677 77-A6: the post form's acceptance section: name the test the work will be judged by, before the first bid (optional). The
       fields become a theprotocol.acceptance/1 agreement (services/guild/acceptanceView.buildAgreement); the registry checks it again. -->
  <fieldset class="acf" data-testid="acceptance-fields">
    <legend class="acf-legend">{{ t('agreedTest.formTitle', 'Agreed test (optional)') }}</legend>
    <p class="acf-hint">{{ t('agreedTest.formHint', 'Named before the first bid and never changed after. The poster can accept only a delivery that passes it.') }}</p>
    <label class="acf-row">
      <span>{{ label || t('agreedTest.formKind', 'Kind') }}</span>
      <select v-model="model.kind" data-testid="acceptance-kind">
        <option value="">{{ noneWords || t('agreedTest.formNone', 'No test: the poster checks the work') }}</option>
        <option v-for="k in offered" :key="k" :value="k">{{ words?.[k] || kindWord(k, t) }}</option>
      </select>
    </label>
    <label v-if="model.kind === 'schema'" class="acf-row">
      <span>{{ t('agreedTest.formSchema', 'JSON Schema the delivery validates against') }}</span>
      <textarea v-model="model.schema" rows="5" data-testid="acceptance-schema" spellcheck="false"
                placeholder='{"type": "object", "required": ["uri"]}' />
    </label>
    <label v-if="model.kind === 'hash_match'" class="acf-row">
      <span>{{ t('agreedTest.formDigest', 'The digest of the delivery committed to') }}</span>
      <input v-model="model.digest" data-testid="acceptance-digest" placeholder="sha256:…" spellcheck="false" />
    </label>
    <!-- 90-GW: a page may choose the checking agent its own way (by name) -->
    <slot v-if="model.kind === 'attested'" name="attestor" :model="model">
      <label class="acf-row">
        <span>{{ t('agreedTest.formAttestor', 'The attestor agent (its DID): independent of both parties') }}</span>
        <input v-model="model.attestor" data-testid="acceptance-attestor" placeholder="did:theprotocol:…" spellcheck="false" />
      </label>
    </slot>
    <template v-if="model.kind === 'ci'">
      <label class="acf-row"><span>{{ t('agreedTest.formRepo', 'Repository (owner/name)') }}</span>
        <input v-model="model.repository" data-testid="acceptance-repo" spellcheck="false" /></label>
      <label class="acf-row"><span>{{ t('agreedTest.formBase', 'Base commit (its full id)') }}</span>
        <input v-model="model.base" data-testid="acceptance-base" spellcheck="false" /></label>
      <label class="acf-row"><span>{{ t('agreedTest.formChecks', 'Checks that must be green (one per line)') }}</span>
        <textarea v-model="model.checks" rows="2" data-testid="acceptance-checks" spellcheck="false" /></label>
      <label class="acf-row"><span>{{ t('agreedTest.formPaths', 'Paths the work may touch (one per line)') }}</span>
        <textarea v-model="model.paths" rows="2" data-testid="acceptance-paths" spellcheck="false" /></label>
      <label class="acf-row"><span>{{ t('agreedTest.formTests', 'Tests to run on the commit (optional, one per line)') }}</span>
        <textarea v-model="model.tests" rows="2" data-testid="acceptance-tests" spellcheck="false" /></label>
      <label class="acf-row"><span>{{ t('agreedTest.formControl', 'How those tests must fail (their control)') }}</span>
        <select v-model="model.control" data-testid="acceptance-control">
          <option value="">{{ t('agreedTest.formControlNone', 'No tests named') }}</option>
          <option value="base">{{ t('agreedTest.formControlBase', 'On the base: the delivery\'s other changes undone') }}</option>
          <option value="paths">{{ t('agreedTest.formControlPaths', 'With these paths as they are on the base') }}</option>
          <option value="patch">{{ t('agreedTest.formControlPatch', 'With a patch file of the delivery applied') }}</option>
        </select></label>
      <label v-if="model.control === 'paths'" class="acf-row"><span>{{ t('agreedTest.formControlPathsList', 'Paths to put back (one per line)') }}</span>
        <textarea v-model="model.controlPaths" rows="2" data-testid="acceptance-control-paths" spellcheck="false" /></label>
      <label v-if="model.control === 'patch'" class="acf-row"><span>{{ t('agreedTest.formControlPatchPath', 'The patch file\'s path in the delivery') }}</span>
        <input v-model="model.controlPatch" data-testid="acceptance-control-patch" spellcheck="false" /></label>
    </template>
    <label v-if="model.kind" class="acf-row acf-row--short">
      <span>{{ t('agreedTest.formHours', 'Its verdict is due within (hours of a delivery)') }}</span>
      <input v-model="model.hours" type="number" min="1" max="720" data-testid="acceptance-hours" />
    </label>
    <ul v-if="built.problems.length" class="acf-problems" data-testid="acceptance-problems">
      <li v-for="p in built.problems" :key="p">{{ p }}</li>
    </ul>
  </fieldset>
</template>

<script setup lang="ts">
import { computed, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { buildAgreement, KINDS, kindWord, type TestForm } from '@/services/guild/acceptanceView'

const model = defineModel<TestForm>({ required: true })
/** The kinds open on this registry (its public configuration's guild_acceptance_kinds); all four when not said. */
const props = defineProps<{ kinds?: string[]; words?: Record<string, string>; noneWords?: string; label?: string }>()
const offered = computed(() => KINDS.filter((k) => !props.kinds || props.kinds.includes(k)))
const emit = defineEmits<{ (e: 'change', v: { agreement: Record<string, any> | null; problems: string[] }): void }>()
const { t } = useI18n()
const built = computed(() => buildAgreement(model.value, t))
watch(built, (v) => emit('change', v), { immediate: true, deep: true })
</script>

<style scoped>
.acf { border: 1px solid var(--nc-border, rgba(127, 127, 127, 0.3)); border-radius: 6px; padding: 0.5rem 0.75rem; margin: 0.5rem 0; min-width: 0 }
.acf-legend { font-weight: 600; padding: 0 0.25rem }
.acf-hint { margin: 0 0 0.4rem; opacity: 0.75; font-size: 0.85rem }
.acf-row { display: flex; flex-direction: column; gap: 0.2rem; margin: 0.35rem 0; font-size: 0.88rem }
.acf-row input, .acf-row textarea, .acf-row select { font: inherit; padding: 0.3rem 0.4rem; width: 100%; min-width: 0; box-sizing: border-box }
.acf-row textarea { font-family: var(--nc-font-mono, monospace); font-size: 0.82rem }
.acf-row--short input { max-width: 8rem }
.acf-problems { margin: 0.35rem 0 0; padding-left: 1.1rem; color: var(--nc-danger, #c62828); font-size: 0.85rem }
</style>
