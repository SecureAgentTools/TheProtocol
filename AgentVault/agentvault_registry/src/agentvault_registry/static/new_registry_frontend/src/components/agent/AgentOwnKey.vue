<!--
  AgentOwnKey.vue (V0688 87-HK, 87-KS): the key an agent made itself, on its owner's page, and what the agent signs in with. A key the
  agent handed over signs it in and is the only one that gets a certificate for it: its owner sees since when, can switch the client
  secret off once the agent has signed in with the key, and can release the key. A key that only has a certificate (the agent sent a
  certificate request of its own) is shown with it. The panel says what the registry knows and what it does not: it never saw the
  private key, and where the agent keeps that, in a file or in a chip, it cannot tell. An agent without such a key, whose client
  secret works, signs in as ever: nothing is drawn.
-->
<template>
  <ReadFailedNotice v-if="failed" dense data-testid="agd-own-key-failed" :retry="load"
                    :text="t('agentDetails.ownKey.failed', 'This agent\'s own key could not be read just now.')" />
  <section v-else-if="own || secretOffAt || said" class="ok" data-testid="agd-own-key" :data-state="own ? (held ? 'held' : 'certificate') : 'none'">
    <p v-if="said" ref="saidEl" class="ok-said" tabindex="-1" data-testid="agd-own-key-said">{{ said }}</p>
    <template v-if="own">
      <div class="ok-label">{{ held ? t('agentDetails.ownKey.ownTitle', 'THE AGENT\'S OWN KEY') : t('agentDetails.ownKey.title', 'CERTIFICATE KEY') }}</div>
      <p class="ok-lead">{{ held
        ? t('agentDetails.ownKey.ownLead', 'It signs the agent in, and no other key gets a certificate for this agent. This registry has never seen the private key.')
        : t('agentDetails.ownKey.lead', 'Made by the agent itself. This registry has never seen the private key.') }}</p>
      <dl class="ok-facts">
        <dt>{{ t('agentDetails.ownKey.publicKey', 'PUBLIC KEY') }}</dt>
        <dd>
          <code data-testid="agd-own-key-public">{{ own.public_key }}</code>
          <button type="button" class="ok-copy" :title="t('common.copy', 'Copy')" :aria-label="t('common.copy', 'Copy')"
                  data-testid="agd-own-key-copy" @click="copy(own.public_key)">
            <Icon :name="copied ? 'mdi:check' : 'mdi:content-copy'" />
          </button>
        </dd>
        <dt>{{ t('agentDetails.ownKey.keyId', 'KEY ID') }}</dt>
        <dd><code data-testid="agd-own-key-id">{{ own.key_id }}</code> <span>{{ own.alg }}</span></dd>
        <template v-if="own.held_at">
          <dt>{{ t('agentDetails.ownKey.handedOver', 'HANDED OVER') }}</dt>
          <dd data-testid="agd-own-key-held">{{ at(own.held_at) }}</dd>
          <dt>{{ t('agentDetails.ownKey.lastSignIn', 'LATEST SIGN-IN') }}</dt>
          <dd data-testid="agd-own-key-signed-in">{{ own.last_signed_in_at ? at(own.last_signed_in_at) : t('agentDetails.ownKey.notYet', 'not yet') }}</dd>
        </template>
        <template v-else-if="own.first_certificate_at">
          <dt>{{ t('agentDetails.ownKey.first', 'FIRST CERTIFICATE') }}</dt>
          <dd>{{ at(own.first_certificate_at) }}</dd>
        </template>
        <dt>{{ t('agentDetails.ownKey.latest', 'LATEST CERTIFICATE') }}</dt>
        <dd data-testid="agd-own-key-latest">{{ latest }}</dd>
        <template v-if="held">
          <dt>{{ t('agentDetails.ownKey.secret', 'CLIENT SECRET') }}</dt>
          <dd data-testid="agd-own-key-secret">{{ secretOffAt
            ? tp('agentDetails.ownKey.secretOff', 'switched off on {at}', { at: at(secretOffAt) })
            : t('agentDetails.ownKey.secretWorks', 'works beside the key') }}</dd>
        </template>
      </dl>
      <p v-if="!held" class="ok-note">{{ t('agentDetails.ownKey.note', 'The agent sent a certificate request with the public half only. Where it keeps the private key, in a file or in a chip, this registry cannot tell.') }}</p>
      <template v-else>
        <p class="ok-note">{{ t('agentDetails.ownKey.where', 'Where the agent keeps the private key, in a file or in a chip, this registry cannot tell.') }}</p>
        <p v-if="secretOffAt" class="ok-note" data-testid="agd-own-key-on-again">{{ t('agentDetails.ownKey.onAgain', 'Resetting the credentials switches the client secret on again, as a new one. The key goes on working.') }}</p>
        <p v-else-if="!own.signed_in_at" class="ok-note" data-testid="agd-own-key-off-after">{{ t('agentDetails.ownKey.offAfter', 'The client secret can be switched off once the agent has signed in with its key.') }}</p>
        <div class="ok-acts">
          <button v-if="!secretOffAt && own.signed_in_at" type="button" class="ok-act" data-testid="agd-own-key-secret-off" @click="decide('secret-off', $event)">
            {{ t('agentDetails.ownKey.switchOff', 'Switch the client secret off') }}
          </button>
          <button type="button" class="ok-act" data-testid="agd-own-key-release" @click="decide('release', $event)">
            {{ t('agentDetails.ownKey.release', 'Release the key') }}
          </button>
        </div>
        <p class="ok-note">{{ t('agentDetails.ownKey.notYours', 'If you did not set this key up: reset the agent\'s credentials first, then release the key.') }}</p>
      </template>
    </template>
    <template v-else-if="secretOffAt">
      <div class="ok-label">{{ t('agentDetails.ownKey.signIn', 'SIGN-IN') }}</div>
      <p class="ok-lead" data-testid="agd-own-key-no-way">{{ tp('agentDetails.ownKey.noWay', 'The client secret was switched off on {at}, and this registry holds no key of the agent\'s own: the agent cannot sign in. Resetting its credentials gives it a new client secret.', { at: at(secretOffAt) }) }}</p>
      <div class="ok-acts">
        <router-link class="ok-act" :to="{ name: 'my-agents', query: { reset: agentDid } }" data-testid="agd-own-key-reset">
          {{ t('quickOnboarding.reset.submit', 'Reset credentials') }}
        </router-link>
      </div>
    </template>
    <OwnKeyActDialog :act="deciding" :did="agentDid" :name="agentName" :secret-off="!!secretOffAt" @close="undecided" @done="decided" />
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import OwnKeyActDialog from './OwnKeyActDialog.vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { readOwnKey, type AgentOwnKey, type AgentSignIn, type OwnKeyAct } from '@/services/api/agentOwnKey'

const props = defineProps<{ agentDid: string; agentName?: string }>()
const { t, tp } = useI18n()

const own = ref<AgentOwnKey | null>(null)
const secretOffAt = ref<string | null>(null)
const failed = ref(false)
const copied = ref(false)
const held = computed(() => !!own.value?.held_at)
/** what the owner is deciding (the dialog is open), and what came of it */
const deciding = ref<OwnKeyAct | null>(null)
const said = ref('')
const saidEl = ref<HTMLElement | null>(null)

function show(now: AgentSignIn | null) {
  own.value = now?.own_key ?? null
  secretOffAt.value = now?.client_secret_off_at ?? null
}
async function load() {
  const did = props.agentDid
  let now: AgentSignIn | null = null
  let broken = false
  try { now = await readOwnKey(did) } catch { broken = true }
  if (did !== props.agentDid) return          // the page shows another agent by now
  show(now)
  failed.value = broken
}
watch(() => props.agentDid, () => {
  show(null); failed.value = false; deciding.value = null; said.value = ''
  void load()
}, { immediate: true })

function at(iso: string): string {
  return new Date(iso).toLocaleString(appLocale(), { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
const latest = computed(() => {
  const { last_certificate_at: from, certificate_until: until } = own.value ?? {}
  if (!from || !until) return t('agentDetails.ownKey.notYet', 'not yet')
  const words = { at: at(from), until: at(until) }
  return new Date(until).getTime() > Date.now()
    ? tp('agentDetails.ownKey.valid', '{at}, valid until {until}', words)
    : tp('agentDetails.ownKey.ranOut', '{at}, expired {until}', words)
})

let asker: HTMLElement | null = null
function decide(act: OwnKeyAct, e: Event) {
  asker = e.currentTarget as HTMLElement
  said.value = ''
  deciding.value = act
}
function undecided() {
  deciding.value = null
  void nextTick(() => asker?.focus())
  void load()                                 // an act whose answer got lost may have gone through
}
async function decided(now: AgentSignIn) {
  said.value = deciding.value === 'release'
    ? t('agentDetails.ownKey.releaseDone', 'The key is released. It signs this agent in no more.')
    : t('agentDetails.ownKey.offDone', 'The client secret is switched off. From now on the agent signs in with its own key alone.')
  deciding.value = null
  show(now)
  await nextTick()
  saidEl.value?.focus()                       // the button that was pressed is gone, and this says what it did
}

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = true
    setTimeout(() => { copied.value = false }, 1500)
  } catch { /* the browser keeps its clipboard closed; the key can still be selected */ }
}
</script>

<style scoped>
.ok { font-size: 0.8rem; color: rgba(226, 232, 240, 0.85); }
.ok-label { font-family: 'IBM Plex Mono', monospace; font-size: 0.62rem; letter-spacing: 0.14em;
  color: rgba(var(--nc-primary-rgb), 0.8); margin-bottom: 8px; }
.ok-lead { margin: 0 0 10px; max-width: 70ch; }
.ok-said { margin: 0 0 14px; max-width: 70ch; color: #b7ffd9; }
.ok-said:focus { outline: none; }
.ok-said:focus-visible { outline: 2px solid var(--nc-primary); outline-offset: 4px; border-radius: 4px; }
.ok-facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 16px; margin: 0; align-items: center; }
.ok-facts dt { font-family: 'IBM Plex Mono', monospace; font-size: 0.6rem; letter-spacing: 0.12em; color: rgba(148, 163, 184, 0.9); }
.ok-facts dd { margin: 0; display: flex; align-items: center; gap: 10px; min-width: 0; }
.ok-facts code { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 0.78rem; overflow-wrap: anywhere; }
.ok-copy { background: none; border: none; color: inherit; cursor: pointer; min-width: 32px; min-height: 32px; flex: 0 0 auto; }
.ok-note { font-size: 0.74rem; color: rgba(148, 163, 184, 0.95); margin: 10px 0 0; max-width: 70ch; }
.ok-acts { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.ok-act { display: inline-flex; align-items: center; min-height: 32px; padding: 4px 12px; border-radius: 6px; cursor: pointer; font: inherit;
  font-size: 0.76rem; color: rgba(226, 232, 240, 0.95); text-decoration: none; background: rgba(var(--nc-primary-rgb), 0.06);
  border: 1px solid rgba(var(--nc-primary-rgb), 0.3); }
.ok-act:hover { border-color: rgba(var(--nc-primary-rgb), 0.6); }
.ok-act:focus-visible { outline: 2px solid var(--nc-primary); outline-offset: 2px; }
@media (max-width: 560px) {
  .ok-facts { grid-template-columns: minmax(0, 1fr); gap: 2px; }
  .ok-facts dd { margin-bottom: 8px; }
}
</style>
