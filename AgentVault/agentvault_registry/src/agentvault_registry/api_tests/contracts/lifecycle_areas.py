"""The MCP tester's AREA MAP (V0670 70-T4; the tester's half of the maintainer's room seq 6338): which lifecycle belongs to which area of the product, so a
change can be proven by running the areas it touched, as easily as the whole flow, and the rows of a scoped run are the same rows a whole run writes for those areas.

The six areas of V0669 (code changes, tools/list and presets, the Guild, templates and the v1 accept, rooms and chat, organizations) are kept exactly as that
release's scoped run named them, with the V0670 lifecycles that belong to them added; every other lifecycle of the registry is in one more area. A lifecycle no
area names fails tests/test_mcp_lifecycle_areas_v0670.py: a new lifecycle is placed in an area in the commit that adds it (or the build is red).

How a scoped run is made, all of it the flow's own (nothing is re-implemented):
  * MCP_LIFECYCLE_AREAS=5,6 (comma-separated area ids; unset or "all" = every lifecycle, byte-identical to a whole run) narrows the lifecycle phase in
    test_flow_mcp_lifecycle; the flow's setup, its contract sweep and its verdict lines run as they do in a whole run.
  * The lifecycle phase records which lifecycle wrote which row (RecordingOutcomes, a dict that notes the running lifecycle by a context variable: a lifecycle is one
    asyncio task, so the answer holds under the phase's concurrency) and returns it in the flow's values (`lifecycle_row_owners`). The rows of an area are the rows
    its lifecycles wrote: the same rows in a scoped run and in a whole run.
  * `render_report` prints, per area, the rows healthy, failed and not measured, then the flow's own verdict line ("Done. passed=... failed=... ...").
`python -m agentvault_registry.api_tests.run_areas --areas 5,6` runs it inside a registry container (the tester runs inside its target).

Which areas a change touches (V0682 82-SR): each area also names the source files whose change it proves (`paths`, globs over the AgentVault repository), and
SHARED_PATHS names the files every area proves (the models, the app, the migrations, the MCP dispatch, the TEG, the flow itself ...): a change there runs the whole
flow, honestly, rather than a guess. `select(changes, texts)` turns a diff into the areas to run: a path an area's globs claim selects that area; a line of a
lifecycle's own code (its entry in a LIFECYCLES list, or its runner) selects that lifecycle's area, and any other line of a tester module is shared; a source
module no glob claims runs every area and is listed (tests/test_lifecycle_area_paths_v0682.py fails on one: place a new module in the commit that adds it); a path
outside the tester's reach (tests, docs, the console, other components) selects nothing and is listed. The stack's scripts/fesuite/run_scope.py reads this module
at the diff's newer commit and runs the areas it selects, so this module imports the standard library alone."""
from __future__ import annotations

import ast
import contextlib
import contextvars
import functools
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

ENV_NAME = "MCP_LIFECYCLE_AREAS"
OWNERS_KEY = "lifecycle_row_owners"

# A path glob names files of the AgentVault repository: relative to the registry package (PKG) unless it starts with "/", then relative to the repository's
# root. `*` is any run of characters inside one directory, `**/` any number of directories, `**` at the end anything below, `{a,b}` either text; case is
# ignored (a broader match only runs more, never less).
PKG = "agentvault_registry/src/agentvault_registry/"
TESTER = PKG + "api_tests/"
CONTRACTS = TESTER + "contracts/"


def _globs(text: str) -> Tuple[str, ...]:
    text = re.sub(r"\{[^}]*\}", lambda m: re.sub(r"\s+", "", m.group(0)), text)
    return tuple(t[1:] if t.startswith("/") else PKG + t for t in text.split())


@dataclass(frozen=True)
class Area:
    id: str
    name: str
    lifecycles: Tuple[str, ...]
    paths: Tuple[str, ...] = ()


def _a(id_: str, name: str, names: str, paths: str = "") -> Area:
    return Area(id_, name, tuple(names.split()), _globs(paths))


# Areas 1-6: V0669's, in the order its scoped run named them, plus the V0670 lifecycles that belong there.
# Areas 7-13: every other lifecycle of the registry.
# V0682 cut 2 merges three branches beside this map that add source modules: core/regulator_writes (imported by core/federation_auth: area 11),
# services/switch_tree and services/switch_manifest (routers/admin_health: area 13), and services/funds_hold with background_tasks/funds_hold_expiry
# (16 importers over nine areas: SHARED_PATHS below). Each is named inside a glob that also names a file of this tree, so the ratchet holds when
# the cut brings them.
# V0683: mcp/learned_toolsets (the listing ?mode=learned answers, read by mcp/server) is area 2's, beside the other listing modules.
# V0686: routers/admin_files, services/admin_files and mcp/tools_files (the admin Files page: one filtered, paged list and one summary over every
# store) are area 13's, beside the other admin reads; its probes of filters, pages, bounds and refusals are the ones that list needs.
# V0687: how an escrow's end is paid (escrow_end) and how a held payout is ended (held_ending, by transfer_records) is the same for a contract and a
# Guild order, and an organization's agent has a door to its own orders' (held_payout): areas 3, 4 and 6. How delivered work ends whose treaty has
# ended (treaty_held) is the disputes' and the federation's; what a call to another registry carries (core/peer_credentials) is every area's.
AREAS: Tuple[Area, ...] = (
    _a("1", "Code changes", "earned_code_changes earned_code_distributions",
       """{routers,services}/code_*.py mcp/tools_code_*.py {routers,services}/content_change*.py {routers,services}/repo_account*.py
          {routers,services}/distribution_*.py routers/admin_release_channel.py core/release_*.py
          background_tasks/{code_passport_standing,repo_account_worker,release_channel_checker}.py"""),
    _a("2", "tools/list, presets, agent-card reads", "mcp_protocol_conformance agent_card_reads",
       """mcp/tool_{aliases,categories,compact,metadata}.py mcp/tools_gateway.py mcp/{prompts,resources,protocol_version,mcp_tasks,pocket_links,learned_toolsets}.py
          routers/{agent_cards,anp_discovery,card_icons,dev_card,admin_landing}.py services/a2a_v1/** services/card_*.py services/landing_selection.py
          core/registry_identity.py"""),
    _a("3", "The Guild", "earned_guild_local earn_guild_order_room dispute_paths earned_disputes earn_backlog earn_work_rounds earn_open_order",
       """{routers,services,background_tasks}/guild*.py guild_card_resync.py mcp/tools_guild.py {routers,services}/backlog*.py mcp/tools_backlog.py
          {routers,services}/work_*.py {routers,services}/dispute*.py routers/federation_disputes.py background_tasks/reactor_dispute_filed.py
          services/{payout_*,escrow_end,held_ending,held_payout,treaty_held,transfer_records,related_party,owner_reads,deal_thread_events,pulse,hand_again,work_steps,work_ways,order_ways,ruling_parts}.py
          {routers,services}/{contributor_track,declared_links}.py"""),
    _a("4", "Templates and the v1 contract accept",
       "earn_workflow_templates earned_contracts contract_safe_paths contract_submit_paths earned_contract_template_purchase "
       "earn_agent_workflows earn_acceptance_tests earn_quantum_acceptance earn_v0690_mw_contracts earn_ways_91cp",
       """{routers,services}/workflow*.py mcp/tools_workflow*.py mcp/tools_ways.py {routers,services}/contract*.py {routers,services}/acceptance*.py mcp/tools_acceptance.py
          services/{escrow,escrow_end,held_ending,held_release,transfer_records,service_purchase,settlement_saga,liability,deadline_grace,physical_weights,numeric_tolerance,
          hand_again,work_steps,work_ways,work_proposals,ruling_parts}.py
          routers/{liability,quantum_acceptance}.py
          background_tasks/{contract_reaper,contract_xframe_worker,reactor_contract_mirrored,org_workflow_sweeper,liability_expiry}.py"""),
    _a("5", "Rooms and chat", "chat_requests_blocks_and_leave earn_chat_tools_v0652 earn_chat_approvals earn_chat_plans earn_chat_room_roles "
       "earn_agent_presence earn_v0690_tools",
       """{routers,services,background_tasks}/chat*.py mcp/tools_chat*.py mcp/tools_presence.py {routers,services}/assistant*.py routers/websocket.py
          services/{room_*,contact_policy,deal_thread_events,agent_presence,pubsub_backoff,webpush}.py
          background_tasks/{session_offline_watch,push_notify,reactor_push_notify}.py"""),
    # area 6 names the pack module by a glob (compliance_pack*): tests/test_content_changes_checker_v0667.py counts every source file that
    # spells the module's name as a reader of the stored packs, and this map reads none
    _a("6", "Organizations", "organization_full_crud org_team_full_crud org_assign_unassign org_member_invite earn_org earned_guild_org_door",
       """{routers,services,background_tasks}/org*.py {routers,services,background_tasks}/guild*.py background_tasks/reactor_org_*.py
          services/{arrivals,fx_arrivals,compliance_pack*,pack_*,escrow_end,held_ending,held_payout,transfer_records,hand_again,work_steps,work_ways,work_proposals}.py core/csv_text.py"""),
    _a("7", "Money, payments, staking and engagements",
       "a2a_payment a2a_payment_balance a2a_settle_race funding_approve_reject transfer_direct transfer_settlement money_idempotent_replay amount_bounds earn_reads_money earn_writes_money earn_compared_money earn_compared_private earn_compared_trade earn_compared_reads earn_compared_market earn_compared_held earn_compared_acts earn_compared_limits "
       "overdraft_race teg_direct_paths teg_policy create_teg_policies_batch auto_compound stake_response_shape earned_staking earned_bond "
       "earned_system_transfer earn_bridge_retired treasury_jwks_shape earned_engagement earn_permission_who",
       """routers/{a2a_payment,a2a_collect,teg_*,token_bridge,staking*,funding_requests,fiat_onramp,exchange*,endpoints_tokenomics_proxy,balance_reconcile,system,
          reputation_bond,solvency_card,stock_card,track_record,supply_auditor_admin,saga_timeout_admin,cross_teg_sweeper_admin}.py
          services/{arrivals,escrow,settlement_saga,smart_transfer,regulated_transfers,a2a_collect,a2a_cross_root,payee_notice,cross_root_reservations,reward_funding,dynamic_apy_engine,vetoken_calculator,force_unstake,slash_steps,one_run,units_number,held_units,
          spend_approvals,spend_doors,what_may_i,solvency_card_builder,stock_card_builder,share_certificate,transaction_fee_service,teg_*,fx_*,exchange_*,passport_sizing,staking_rewards_service,
          stripe_checkout,fiat_*,reputation_bond,payout_*,spawn_anchor,ledger_unavailable,track_record,membership,open_transfers}.py services/fiat_providers/**
          background_tasks/{a2a_payment_expiry,open_transfer_sweeper,bridge_expiry,staking_distributor,velocity_snapshot,supply_auditor,auditor_worker,saga_timeout_checker,
          es_emit_outbox_drainer,idempotency_kept_sweeper,treasury_*,fx_*,gateway_float_keeper,price_alert_watcher,exchange_settlement,forfeiture_retry,
          genesis_grant_retry,balance_reconciliation_guard,liquid_balance_reconciler,eventstore_balance_sync,teg_partner_keeper,fiat_*,reactor_payment_received,
          reactor_bridge_transfer_expired,reactor_balance_corrected,reactor_supply_invariant_breach,reactor_funding_request_created,reactor_fiat_*,
          reactor_cross_frame_*,reactor_emission_policy_updated,reactor_fx_arrivals}.py
          core/{agora_*,exchange_metrics,staking_gate,settlement_origin,fiat_switch,frame_currency,ledger_names,auditor_rules}.py
          api_tests/contracts/{a2a_settle_race,overdraft_race,unit_moves,earned_ad_v0690_may,earned_ad_v0690_keys}.py"""),
    _a("8", "Agents, identity and flare",
       "agent_clone_export_delete agent_self_delete agent_admin_paths earn_agent_admin earn_dev_agents earn_agent_flag mtls_toggle signing_keys_rotate "
       "earn_funds_hold earn_writes_admin earn_writes_agent revocation self_revocation_safe earn_onboard_agent_name earned_onboard_bundle flare flare_celebration_ack earn_flare achievement_claims achievement_claim "
       "earn_v0690_mw_sign_out",
       """{routers,services}/memory*.py mcp/tools_memory.py background_tasks/agent_sessions_clear.py
          {routers,services}/agent*.py routers/{agents*,internal_agents,onboarding,flare_shop,agent_delegation_api,agent_authz_api,agent_mtls,
          developers_signing,public_badge,enforcement_admin,enforcement_agent,agent_signing_keys_admin,dev_card,physical}.py {routers,services}/onboard*.py
          {routers,services}/flare*.py {routers,services}/achievement*.py routers/admin_achievement_rewards.py identity/** agent_templates/** core/{registry_identity,machine_proxy_mode}.py
          services/{canary_secret,spiffe_canonical,spawn_anchor,export_import_service,coordinated_suspension,showcase_visitor,anp_*,did_document_fetch,ed25519_keys,home_extensions,card_*,
          xreg_*,enforcement_*,owner_change,owner_freeze,safe_park,evidence_anchors,physical_caveats,physical_presence,limit_test_desk,limit_tests}.py
          background_tasks/{agent_*,attestation_*,reactor_agent_*,showcase_visitor_sweeper,revocation_drill}.py
          api_tests/contracts/{achievement_claims,revocation}.py"""),
    _a("9", "Accounts, teams and support",
       "auth_register_and_logout self_account_on_throwaway earned_auth_chain dev_profile_update dev_location_update notifications_2fa api_key_full_crud earn_reads_accounts earn_writes_account "
       "key_scopes team_member_add_remove earn_developer_admin earn_platform_admin support_ticket earn_support_review earn_support_played_v0652 earn_compared_rights earn_compared_access "
       "earn_compared_doors earn_compared_mine",
       """routers/{auth_2fa,account_deletion,developers,beta_access,admin_invite_codes,admin_developers,admin,notifications,device_push,push_login,support,
          legal,mail_relay,admin_mail_fleet,admin_email_preview,admin_broadcast,tutorial_sessions,admin_tutorial,phone_fabric,geocode,declared_links,
          dev_card}.py
          services/{two_factor_auth,webauthn,stepup,notification_*,device_*,legal_acceptance,security_notices,developer_population,consent_posture,
          tutorial_session,webpush,chat_support,account_erasure}.py services/phone/** templates/** email_utils.py
          background_tasks/{account_deletion_worker,broadcast_*,notification_log_retention,phone_session_reaper,push_notify,liability_expiry,device_removal_due,
          reactor_developer_*,reactor_admin_broadcast_received}.py
          core/{legal_versions,phone_fabric_gate,operator_mail}.py api_tests/contracts/key_scopes.py"""),
    _a("10", "Developer tooling: bundles, pipelines, deployments, webhooks, forge",
       "bundle_full_crud bundle_download_safe pipeline_full_crud deployment_safe_paths earn_cicd earn_downloads_as_served webhook_full_crud earned_forge_eval",
       """{routers,services}/bundle*.py services/bundles/** {routers,services}/*cicd*.py {routers,services}/webhook*.py {routers,services}/forge*.py
          {routers,services}/eval*.py forge_flags.py services/proxy_status.py
          routers/{downloads,admin_evals,docker_token_auth,agent_logs,proxy_status,sandbox_proxy,sandbox_webhook_sink}.py
          background_tasks/{bundle_*,eval_runner,webhook_retry_worker,reactor_cicd_notification,reactor_webhook_retry_exhausted}.py"""),
    _a("11", "Federation, operators and registries",
       "federation_safe_paths earn_federation earn_ephemeral_licences earn_ephemeral_peers earn_ephemeral_value earn_oauth_trust earn_slash_order earn_reads_federation "
       "earned_guild_cross_registry cross_registry_canary_recipient earn_audit_grants earn_open_order_across",
       """{routers,services,background_tasks}/federation*.py {routers,services}/frame_*.py {routers,services}/operator*.py
          routers/{cloud_operators,admin_federation,admin_jurisdiction,admin_registry_card,registry_health,registry_logos,public_directory,
          public_fresh_network,public_reach_probe,registry_card,consul_admin,agent_locations,oauth_federation,regulatory_certificates,audit_grants,
          canary_*,admin_canary,agent_card_drift_admin,agent_card_pullsync_admin,spire_jwks,mcp_tester_sandbox}.py
          services/{parent_refusals,peer_*,partner_identity,registry_card*,registry_key_archive,registry_logos,directory_*,trust_*,cloud_provisioner,cloud_setup,jurisdiction,compliance_*,regulat*,
          listing_propagation,enforcement_propagation,xreg_*,slash_order,slash_steps,topology_facts,reachability_card,agent_reachability,host_observe,oauth_*,
          audit_*,card_address,spire_ops_client,agent_spire,licence*,partner_treaty,partner_binding,partner_removal,treaty_*,mcp_tester_targets}.py
          background_tasks/{peer_*,compliance_*,license_drift_monitor,directory_*,regauth_countersign_watch,agent_card_pullsync,canary_*,
          reactor_canary_validator,reactor_federation_*,reactor_frame_federation_*,reactor_registry_*,reactor_peer_*,reactor_operator_*,
          reactor_jws_verify_failed_throttle,reactor_compliance_dry_run_drift,reactor_drift_detected,reactor_agent_card_drift,reactor_cross_frame_*,
          teg_partner_keeper,xreg_revoke_retry}.py
          security_oauth/** host_work.py federation_helper.py peer_name_check.py mcp/tools_audit.py core/registry_identity.py
          core/{federation_*,frame_*,operator_*,parent_lane,peer_group,licence_identity,mainframe_gate,host_reach,network_profile,spire_mtls_client,
          svid_server,jwt_svid_provider,api_test_proxy_key,regulator_writes}.py"""),
    _a("12", "Governance, disputes, reputation and attestations",
       "governance_proposal earned_tally commons_season log_enhanced_dispute reputation_eigentrust_setup trust_score_newest_epoch earned_reputation_signals "
       "attestation_schedule attestation_full zk_v2_attestations earned_teg_attestation",
       """{routers,services}/governance*.py {routers,services}/commons*.py mcp/tools_commons.py {routers,services}/membership*.py
          {routers,services}/reputation*.py routers/{federation_ballots,attestations,collusion_admin,disputes_enhanced,regulatory_certificates}.py
          services/{federation_ballot,eigentrust_engine,bayesian_trust,local_trust_updater,collusion_detector,vetoken_calculator,trust_replay,ruling_amount,dispute_*,
          attestation_signer}.py verifier/** mcp/tools_audit.py
          background_tasks/{eigentrust_worker,auto_tally,collusion_worker,attestation_*,reactor_attestation_*,reactor_proposal_tallied}.py
          core/{reputation_manager,zkp_verifier,slash_attestation_mode}.py api_tests/contracts/zk_v2_attestations.py /agentvault_circuit_registry/**"""),
    _a("13", "Platform reads and the hygiene probes",
       "owner_scoping pagination_partition page_bounds list_detail input_hygiene unique_create_race type_confusion write_hygiene value_range filter_honesty earn_reads_workers earn_reads_events earn_reads_health earn_reads_simulator earn_reads_tester_views earn_reads_tools_mail earn_reads_canaries earn_reads_worker_events earn_reads_operations earn_reads_proxies earn_reads_computed "
       "enum_filter safe_invalid_input_paths circuit_reads misc_safe mcp_audit_log_recent earned_public_reads "
       "earned_by_design earn_quantum_workload earn_swarm_scanner earn_forensic_finding",
       """routers/{public_*,metrics,admin_health,admin_forensic_outflow,admin_diagnostics,mcp_audit_log,mcp_tester*,admin_api_test,console_suite,quantum_*,compute_agent_cards,physical_agent_cards,
          voice_pack,speech,
          admin_simulation,admin_opa,admin_command,outside_images,demo_responder,card_icons,admin_agents,agent_flags_admin,agent_health_admin,
          enforcement_admin,admin_files}.py
          services/diagnostics/** services/{quantum_*,compute_*,physical_agent_card,speech_pack,log_metrics,active_alerts,env_catalog,emission_policy_view,admin_audit,admin_route_rule,
          mcp_tester_targets,outside_images,host_observe,teg_stream_metrics,switch_manifest,switch_tree,forensic_findings,swarm_detect,forensic_flow,forensic_seam,
          forensic_outflow,forensic_readers,forensic_verdict,admin_files}.py mcp/{tools_quantum,tools_forensics,tools_files}.py
          background_tasks/{recent_events_ring,vitals,forensic_scanner,swarm_scanner,audit_retention_worker,audit_words_cleanup,idle_txn_reaper,agent_request_rollup,
          release_channel_checker,reactor_admin_broadcast_received}.py core/{quantum_mode,compute_mode,physical_mode,showcase_input}.py
          api_tests/contracts/{enum_filter,filter_honesty,input_hygiene,list_detail,pagination_partition,type_confusion,unique_race,value_range,
          write_hygiene,earned_ad_reads_ops}.py"""),
)

# The files every area proves: whatever every lifecycle passes through (the app, its models and migrations, its auth, the MCP dispatch and the four tool
# modules that hold the tools of many areas, the leader and the reactor base, the shared cores), what the registry's image is built from (its pins, its
# server config, the client library it installs), the TEG every money move goes through, and the tester's own flow, fixtures and sweep. A change here runs
# the whole flow.
SHARED_PATHS: Tuple[str, ...] = _globs("""
  __init__.py main.py config.py secure_config.py database.py models.py models_enhanced.py schemas.py schemas_enhanced.py schemas_secure.py schemas_2fa.py
  security.py security_utils.py errors.py event_emitter.py event_store_integration.py teg_client.py feature_flags.py gunicorn_worker.py ending.py stopping.py
  migration_bridge.py input_validators.py identifiers.py cache_invalidation.py activity_bridge.py opa_*.py agent_authz.py agent_delegation.py
  server_keymanager.py es_ssl_helper.py crud_agent_enhanced.py crud/** middleware/** sandbox_bootstrap.py sandbox_canary_bootstrap.py operator_seed.py
  prod_seed.py test_seed.py static_schemas/** cli/** tasks/**
  routers/{__init__,utils,auth,auth_secure,waiting}.py services/{__init__,asleep,asleep_moves,funds_hold,act_words,promise_stop,silence,spend_taken,step_notices,step_outbox,waiting}.py services/idempotency/**
  mcp/{__init__,server,server_admin,auth_bridge,audit,audit_sanitizer,audit_words,arguments,tool_result,refusal,tool_switches,route_constraints,binary_answers,
  oauth,money_answer,tools_developer,tools_agent,tools_admin,tools_discovery}.py
  background_tasks/{__init__,leader,_worker_base,reactor_base,reactor_helpers,reactor_poller,reactor_store,funds_hold_expiry}.py
  core/{__init__,access_log_mask,actor_fields,auth_tiers,caller_errors,client_ip,dsn,es_url_for_target,event_catalog,first_boot,image_sniff,journal,log_identity,
  metrics_multiproc,metrics_public,outbound_guard,path_segment,process_identity,prom_self,public_url,registry_environment,registry_slug,sandbox_creds,
  secret_hash,tls_client,web_address,base_network_params,card_stub,policy_marks,legacy_surfaces,mtls_auth,observability_urls,provider_facts,
  typed_refusal,landing_page,peer_credentials,peer_reader,crawl_rows,crawl_reach,host_names,own_addresses,unread}.py
  api_tests/{__init__,base,enhanced_base,auth_manager,endpoint_timeouts,request_bodies,http_road,probe_meter,fixture_tags,endpoints_registry,
  multiframe_helpers,test_fixes,test_fixes_extended,test_results_analyzer,zkp_v2_helpers,run_areas}.py api_tests/core/** api_tests/fixtures/**
  api_tests/categories/__init__.py api_tests/categories/flow_mcp_lifecycle/** api_tests/federation_suite/broadcast_cleanup.py
  api_tests/contracts/{__init__,earned_fixtures,mcp_switches,mcp_tier_consistency,earned_admin_dev,earned_ad_pair_last,lifecycle_areas,flow_guard,
  mcp_admin_lifecycles,credential_exposure,critical_words,ledger_agreement,probe_pool,probe_seeds,refusal_reasons,result_shape,wrapper_route_survey}.py
  api_tests/contracts/mcp_contracts*.py api_tests/contracts/*.json
  /agentvault_registry/alembic/** /agentvault_registry/alembic.ini /agentvault_registry/Dockerfile /agentvault_registry/requirements*.txt
  /agentvault_registry/constraints-*.txt /agentvault_registry/pyproject.toml /agentvault_registry/gunicorn_conf.py /agentvault_registry/config/**
  /agentvault_library/src/** /agentvault_library/pyproject.toml
  /agentvault_teg_layer_mvp/src/** /agentvault_teg_layer_mvp/alembic/** /agentvault_teg_layer_mvp/alembic.ini /agentvault_teg_layer_mvp/Dockerfile
  /agentvault_teg_layer_mvp/requirements*.txt /agentvault_teg_layer_mvp/constraints*.txt /agentvault_teg_layer_mvp/pyproject.toml
  /agentvault_teg_layer_mvp/gunicorn_conf.py
""")

BY_ID: Dict[str, Area] = {a.id: a for a in AREAS}
ALL_IDS: Tuple[str, ...] = tuple(a.id for a in AREAS)
_AREA_OF: Dict[str, str] = {}
for _area in AREAS:
    for _n in _area.lifecycles:
        _AREA_OF.setdefault(_n, _area.id)


def area_of(lifecycle: str) -> Optional[str]:
    """The id of the area that names `lifecycle`, or None."""
    return _AREA_OF.get(lifecycle)


def duplicated() -> List[str]:
    """Lifecycle names two areas (or one twice) name: a lifecycle is in exactly one area."""
    seen: Dict[str, int] = {}
    for a in AREAS:
        for n in a.lifecycles:
            seen[n] = seen.get(n, 0) + 1
    return sorted(n for n, c in seen.items() if c > 1)


def unnamed(lifecycles: Iterable[Any]) -> List[str]:
    """The names, among `lifecycles` (the registry's entries or plain names), that no area names."""
    names = [lc.get("name") if isinstance(lc, dict) else lc for lc in lifecycles]
    return sorted(str(n) for n in names if n not in _AREA_OF)


def parse_areas(text: Optional[str]) -> List[str]:
    """Area ids from "5,6" / "all" / "" (= every area). Raises ValueError naming an id that is no area: a typo must not run nothing, or everything, quietly."""
    raw = (text or "").replace(" ", "")
    if raw in ("", "all"):
        return list(ALL_IDS)
    ids = [p for p in raw.split(",") if p]
    bad = [p for p in ids if p not in BY_ID]
    if bad:
        raise ValueError(f"no such area: {', '.join(bad)} (the areas are {', '.join(ALL_IDS)})")
    out: List[str] = []
    for p in ids:
        if p not in out:
            out.append(p)
    return out


def lifecycle_names(area_ids: Sequence[str]) -> List[str]:
    return [n for i in area_ids for n in BY_ID[i].lifecycles]


def selected(lifecycles: Sequence[Dict[str, Any]], areas_text: Optional[str] = None) -> List[Dict[str, Any]]:
    """The registry's lifecycles a run performs: all of them (a new list holding the same entries, in order) unless MCP_LIFECYCLE_AREAS (or `areas_text`) names
    areas. A name in the registry that no area names is refused, never silently left out of a scoped run."""
    text = os.environ.get(ENV_NAME) if areas_text is None else areas_text
    ids = parse_areas(text)
    if ids == list(ALL_IDS):
        return list(lifecycles)
    orphans = unnamed(lifecycles)
    if orphans:
        raise ValueError(f"lifecycles that no area names: {', '.join(orphans)} (place them in lifecycle_areas.AREAS)")
    want = set(lifecycle_names(ids))
    return [lc for lc in lifecycles if lc.get("name") in want]


# ── which areas a change touches (V0682 82-SR) ────────────────────────────────────────────────────────────────────────────────────

def glob_regex(pattern: str) -> str:
    """The regular expression of a path glob (the form above), unanchored."""
    out, i, n = "", 0, len(pattern)
    while i < n:
        if pattern.startswith("**/", i):
            out += "(?:[^/]*/)*"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        elif pattern[i] == "{" and "}" in pattern[i:]:
            end = pattern.index("}", i)
            out += "(?:" + "|".join(glob_regex(alt) for alt in pattern[i + 1:end].split(",")) + ")"
            i = end + 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return out


@functools.lru_cache(maxsize=None)
def _rx(pattern: str) -> "re.Pattern[str]":
    return re.compile(glob_regex(pattern) + r"\Z", re.IGNORECASE)


def matches(path: str, patterns: Iterable[str]) -> bool:
    return any(_rx(p).match(path) for p in patterns)


def is_shared(path: str) -> bool:
    """A file every area proves."""
    return matches(path, SHARED_PATHS)


def claims(path: str) -> List[str]:
    """The ids of the areas whose globs name `path`, in the map's order."""
    return [a.id for a in AREAS if a.paths and matches(path, a.paths)]


def is_source_module(path: str) -> bool:
    """A module of the registry's own source: a .py file of the package outside the console tree (static/) and the testers (api_tests/: the modules the MCP
    flow imports are named by SHARED_PATHS or an area, or define lifecycles; the rest belong to the other testers)."""
    return path.startswith(PKG) and path.endswith(".py") and not path.startswith((PKG + "static/", TESTER))


@dataclass(frozen=True)
class Span:
    """Lines `first`..`last` of a tester module belong to `lifecycles` alone: an entry of its LIFECYCLES list, or the runner of one."""
    first: int
    last: int
    lifecycles: Tuple[str, ...]


def lifecycle_spans(text: str) -> Optional[List[Span]]:
    """The lines of the lifecycles a module defines: each entry of its LIFECYCLES list ({"name": ..., "runner": a function of the module}) and each runner
    (its decorators included), with the names they belong to. None when the module defines no lifecycle, or does not parse."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    spans: List[Span] = []
    runners: Dict[str, List[str]] = {}
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if not any(isinstance(t, ast.Name) and t.id == "LIFECYCLES" for t in targets) or not isinstance(node.value, ast.List):
            continue
        for elt in node.value.elts:
            if not isinstance(elt, ast.Dict):
                continue
            fields = {k.value: v for k, v in zip(elt.keys, elt.values) if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            name = fields.get("name")
            if not (isinstance(name, ast.Constant) and isinstance(name.value, str)):
                continue
            spans.append(Span(elt.lineno, elt.end_lineno or elt.lineno, (name.value,)))
            runner = fields.get("runner")
            if isinstance(runner, ast.Name):
                runners.setdefault(runner.id, []).append(name.value)
    if not spans:
        return None
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in runners:
            first = min([node.lineno] + [d.lineno for d in node.decorator_list])
            spans.append(Span(first, node.end_lineno or node.lineno, tuple(runners[node.name])))
    return spans


def lines_to_lifecycles(spans: Sequence[Span], ranges: Optional[Sequence[Tuple[int, int]]]) -> Tuple[List[str], int]:
    """(the lifecycles whose own lines the changed `ranges` touch, how many changed lines fall outside every lifecycle's own lines). `ranges` are the changed
    lines of the newer text (first, last), both counted; None (the whole file) counts as one line outside."""
    if ranges is None:
        return [], 1
    names: List[str] = []
    outside = 0
    for first, last in ranges:
        for line in range(first, last + 1):
            hit = [s for s in spans if s.first <= line <= s.last]
            if not hit:
                outside += 1
            for s in hit:
                for n in s.lifecycles:
                    if n not in names:
                        names.append(n)
    return names, outside


@dataclass
class Selection:
    """The areas a change runs, and why. `shared` and `unclaimed` run every area; `outside` runs nothing. Every changed path is in at least one of them, never
    dropped: a path two areas claim is a reason of each, and a tester module whose changed lines are partly a lifecycle's own is that lifecycle's reason and
    shared for the rest."""
    areas: List[str]
    why: Dict[str, List[str]] = field(default_factory=dict)
    shared: List[str] = field(default_factory=list)
    unclaimed: List[str] = field(default_factory=list)
    outside: List[str] = field(default_factory=list)

    @property
    def every(self) -> bool:
        return bool(self.shared or self.unclaimed)

    def as_dict(self) -> Dict[str, Any]:
        return {"areas": list(self.areas), "every": self.every, "why": {k: list(v) for k, v in self.why.items()}, "shared": list(self.shared),
                "unclaimed": list(self.unclaimed), "outside": list(self.outside)}


def select(changes: Mapping[str, Optional[Sequence[Tuple[int, int]]]], texts: Optional[Mapping[str, str]] = None) -> Selection:
    """The tester areas a diff runs. `changes` maps each changed path (repository-relative) to its changed line ranges in the newer commit (None: the whole
    file); `texts` holds the newer text of the changed tester modules (api_tests/contracts/*.py), so that a line of a lifecycle's own code selects that
    lifecycle's area alone. A path is shared (every area), claimed (its areas), a tester module read by its lines (a module without its text given: every
    area), an unclaimed source module (every area, listed), or outside the tester (nothing, listed)."""
    texts = texts or {}
    why: Dict[str, List[str]] = {a.id: [] for a in AREAS}
    shared: List[str] = []
    unclaimed: List[str] = []
    outside: List[str] = []

    def add(aid: str, reason: str) -> None:
        if reason not in why[aid]:
            why[aid].append(reason)

    for path in sorted(changes):
        if is_shared(path):
            shared.append(path)
            continue
        hit = claims(path)
        if hit:
            for aid in hit:
                add(aid, path)
            continue
        if path.startswith(CONTRACTS) and path.endswith(".py"):
            if path not in texts:
                shared.append(f"{path}: the whole module (no text given to read its lines)")
                continue
            spans = lifecycle_spans(texts[path])
            if spans is not None:
                ranges = changes[path] or None          # no changed line (a mode change): the whole module, never nothing
                names, lines_outside = lines_to_lifecycles(spans, ranges)
                for n in names:
                    aid = area_of(n)
                    if aid is None:
                        unclaimed.append(f"{path}: lifecycle {n} (no area names it)")
                    else:
                        add(aid, f"{path}: {n}")
                if lines_outside:
                    shared.append(f"{path}: {'the whole module' if ranges is None else f'{lines_outside} line(s) outside every lifecycle'}")
                continue
        (unclaimed if is_source_module(path) else outside).append(path)
    run = list(ALL_IDS) if (shared or unclaimed) else [a for a in ALL_IDS if why[a]]
    return Selection(run, {a: v for a, v in why.items() if v}, shared, unclaimed, outside)


# ── which lifecycle wrote which row ───────────────────────────────────────────────────────────────────────────────────────────────

_CURRENT: "contextvars.ContextVar[Optional[str]]" = contextvars.ContextVar("mcp_lifecycle_running", default=None)


@contextlib.contextmanager
def running(name: Optional[str]) -> Iterator[None]:
    """Marks the code inside as the lifecycle `name` (a context variable: each lifecycle is its own asyncio task, so concurrent lifecycles never mix)."""
    token = _CURRENT.set(name)
    try:
        yield
    finally:
        _CURRENT.reset(token)


class RecordingOutcomes(dict):
    """The lifecycles' shared outcomes dict, noting which lifecycles wrote each key. Everything else about it is a plain dict (the lifecycles read, write,
    pop and test membership as before). A key two lifecycles wrote (two areas can touch one tool) is owned by both: the row is in each of their areas, so a
    scoped run holds every key a whole run holds for its areas (the row's value is the last writer's, as in the flow)."""

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.owners: Dict[str, List[str]] = {}

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__(key, value)
        who = _CURRENT.get()
        if who:
            seen = self.owners.setdefault(str(key), [])
            if who not in seen:
                seen.append(who)

    def setdefault(self, key: Any, default: Any = None) -> Any:
        if key not in self:
            self[key] = default
        return self[key]

    def update(self, *a: Any, **kw: Any) -> None:       # type: ignore[override]
        for k, v in dict(*a, **kw).items():
            self[k] = v

    def pop(self, key: Any, *default: Any) -> Any:
        self.owners.pop(str(key), None)
        return super().pop(key, *default)


# ── the rows of an area, and the report ───────────────────────────────────────────────────────────────────────────────────────────

HEALTHY, FAILED, NOT_MEASURED = "healthy", "failed", "not measured"


def row_key(row: Dict[str, Any]) -> str:
    """The outcome key a result row came from (the tool's name, or the lifecycle's own row name)."""
    data = row.get("responseData") or {}
    tool = data.get("tool")
    if tool:
        return str(tool)
    name = str(row.get("name") or "")
    if name.startswith("MCP tool: "):
        name = name[len("MCP tool: "):]
    if name.endswith(")") and " (tier=" in name:
        name = name[:name.rindex(" (tier=")]
    return name


def row_state(row: Dict[str, Any]) -> str:
    data = row.get("responseData") or {}
    skip = str(data.get("skip_reason") or "")
    if row.get("healthy") and not skip:
        return HEALTHY
    if skip:
        return NOT_MEASURED
    return FAILED


def rows_by_area(result: Dict[str, Any], area_ids: Sequence[str]) -> Dict[str, List[Tuple[str, str, str]]]:
    """{area id: [(state, row key, reason)]} for the rows each area's lifecycles wrote, from a flow result ({"results": rows, "flow_values": {...}})."""
    owners: Dict[str, Any] = dict((result.get("flow_values") or {}).get(OWNERS_KEY) or {})
    out: Dict[str, List[Tuple[str, str, str]]] = {i: [] for i in area_ids}
    for row in result.get("results") or []:
        key = row_key(row)
        who = owners.get(key) or []
        lifecycles = [who] if isinstance(who, str) else list(who)
        data = row.get("responseData") or {}
        why = str(row.get("error") or data.get("skip_reason") or "")
        for aid in dict.fromkeys(area_of(lc) for lc in lifecycles):
            if aid in out:
                out[aid].append((row_state(row), key, why))
    return out


def verdict_line(result: Dict[str, Any]) -> str:
    """The flow's own verdict line, as the tester's run log writes it (routers/mcp_tester.py), from the flow's values."""
    fv = result.get("flow_values") or {}
    rows = result.get("results") or []
    bug_finds = sum(1 for r in rows if "BUG-FIND" in str(r.get("error") or ""))
    return (f"Done. passed={fv.get('passed', 0)} skipped={fv.get('skipped', 0)} failed={fv.get('failed', 0)} tier_drift={fv.get('tier_drift', 0)} "
            f"contract_gap={fv.get('contract_gap', 0)} auth_matrix_violations={fv.get('auth_matrix_violations', 0)} "
            f"cross_frame_drift={fv.get('cross_frame_drift', 0)} latency_regressions={fv.get('latency_regressions', 0)} "
            f"wrapper_drift={fv.get('wrapper_drift', 0)} bug_finds={bug_finds} wall={fv.get('wall_s', 0)}s")


def render_report(result: Dict[str, Any], area_ids: Sequence[str], *, target: str = "") -> str:
    """Per area: healthy, failed and not measured, each non-healthy row with its reason; then the flow's verdict line. A scoped run's counts are the run's own
    (the contract sweep after the lifecycles runs as in a whole run); an area whose lifecycles wrote no row says so instead of reading 0 of 0."""
    by_area = rows_by_area(result, area_ids)
    lines: List[str] = []
    if target:
        lines.append(f"== {target} ==")
    for aid in area_ids:
        area = BY_ID[aid]
        rows = by_area[aid]
        n = {s: sum(1 for r in rows if r[0] == s) for s in (HEALTHY, FAILED, NOT_MEASURED)}
        head = f"Area {aid}: {area.name}: {n[HEALTHY]} healthy, {n[FAILED]} failed, {n[NOT_MEASURED]} not measured  (lifecycles {', '.join(area.lifecycles)})"
        lines.append(head if rows else head + "  [NO ROW: its lifecycles wrote none in this run; not a pass]")
        for state, key, why in rows:
            if state != HEALTHY:
                lines.append(f"   {state}: {key} | {why[:160]}")
    lines.append(verdict_line(result))
    return "\n".join(lines)
