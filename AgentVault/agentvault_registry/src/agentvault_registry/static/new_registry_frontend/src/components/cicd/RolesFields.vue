<template>
  <section data-testid="version-roles">
    <span class="cicd-label">{{ t('agentCicdView.roles.title') }}</span>
    <p class="role-hint">{{ t('agentCicdView.roles.hint') }}</p>

    <fieldset v-for="(row, i) in rows" :key="row.key" class="role" data-testid="version-role">
      <div class="role-line">
        <label class="role-field">
          <span class="cicd-label">{{ t('agentCicdView.roles.name') }}</span>
          <input v-model="row.name" class="cicd-input cicd-input-mono" data-field="name" maxlength="32" />
        </label>
        <label class="role-field role-wide">
          <span class="cicd-label">{{ t('agentCicdView.roles.for') }}</span>
          <input v-model="row.for" class="cicd-input" data-field="for" />
        </label>
      </div>
      <label class="role-field">
        <span class="cicd-label">{{ t('agentCicdView.roles.text') }}</span>
        <textarea v-model="row.text" class="cicd-input" data-field="text" rows="4" style="resize:vertical;" />
      </label>
      <div class="role-line">
        <label class="role-field">
          <span class="cicd-label">{{ t('agentCicdView.roles.model') }}</span>
          <select v-model="row.model" class="cicd-input" data-field="model">
            <option value="">{{ t('agentCicdView.roles.notSet') }}</option>
            <option v-for="m in MODELS" :key="m" :value="m">{{ t(`agentCicdView.roles.models.${m}`) }}</option>
          </select>
        </label>
        <label class="role-field">
          <span class="cicd-label">{{ t('agentCicdView.roles.effort') }}</span>
          <select v-model="row.effort" class="cicd-input" data-field="effort">
            <option value="">{{ t('agentCicdView.roles.notSet') }}</option>
            <option v-for="e in EFFORTS" :key="e" :value="e">{{ t(`agentCicdView.roles.efforts.${e}`) }}</option>
          </select>
        </label>
        <label class="role-field">
          <span class="cicd-label">{{ t('agentCicdView.roles.brief') }}</span>
          <select v-model="row.brief" class="cicd-input" data-field="brief">
            <option value="">{{ t('agentCicdView.roles.notSet') }}</option>
            <option v-for="n in BRIEF_SIZES" :key="n" :value="n">{{ n }}</option>
          </select>
        </label>
      </div>
      <label class="role-field">
        <span class="cicd-label">{{ t('agentCicdView.roles.tools') }}</span>
        <input v-model="row.tools" class="cicd-input cicd-input-mono" data-field="tools" />
      </label>
      <label class="role-field">
        <span class="cicd-label">{{ t('agentCicdView.roles.lanes') }}</span>
        <input v-model="row.lanes" class="cicd-input cicd-input-mono" data-field="lanes" />
      </label>
      <label class="role-field">
        <span class="cicd-label">{{ t('agentCicdView.roles.boards') }}</span>
        <input v-model="row.boards" class="cicd-input" data-field="boards" />
      </label>
      <button type="button" class="cicd-btn cicd-btn-ghost cicd-btn-sm role-remove" data-action="remove-role" @click="rows.splice(i, 1)">
        {{ t('agentCicdView.roles.remove') }}
      </button>
    </fieldset>

    <button v-if="rows.length < ROLES_MOST" type="button" class="cicd-btn cicd-btn-ghost cicd-btn-sm" data-action="add-role"
      @click="rows.push(roleRow())">+ {{ t('agentCicdView.roles.add') }}</button>
  </section>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { BRIEF_SIZES, EFFORTS, MODELS, ROLES_MOST, roleRow, type RoleRow } from './roleRows'

/** The rows are the parent's own list: changed in place, so the form reads them at its submit. */
defineProps<{ rows: RoleRow[] }>()
const { t } = useI18n()
</script>

<style scoped>
.role-hint { margin: 2px 0 8px; font-size: 11px; color: var(--cicd-text-dim); }
.role { border: 1px solid var(--cicd-border); border-radius: var(--cicd-radius); padding: 10px; margin: 0 0 10px; display: flex;
  flex-direction: column; gap: 8px; min-width: 0; }
.role-line { display: flex; flex-wrap: wrap; gap: 8px; }
.role-field { display: flex; flex-direction: column; flex: 1 1 130px; min-width: 0; }
.role-wide { flex: 3 1 220px; }
.role-remove { align-self: flex-end; }
</style>
