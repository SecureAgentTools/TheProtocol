"""V0690 90-MW: what the MCP tester counts as looking at a writing tool's effect, besides the rows the effect survey finds itself.

tests/mcp_effect_row_survey.py reads the tester's source for rows that look at what a tool changed (a contract's effect check, a
read marked verify_against=, an effect or bug-find helper, a step that asks for events). Two kinds of answer it cannot read from a
call are declared here, each with its sentence:

- COUNTED: a tool whose effect a LATER row of the same lifecycle or batch already reads back through another door, or a flow of
  the federation suite reads back (the survey reads api_tests/contracts only); the row or the flow's legs are named, and counted
  for the tool instead of a second row.
- NOT_MEASURED: a tool whose effect is not looked at, and why (switched off here, it needs a mail, a phone or a person, it is final,
  it stores nothing, so its answer is the effect, or no door shows it: then the missing door is named, a finding of 90-MW, not fixed
  there).

Every key is a tool's bare name (without theprotocol_); tests/test_mcp_effect_row_survey_90mw.py holds both tables to tools that
exist and write.
"""
from __future__ import annotations

from typing import Dict, Tuple

_DOORS = "test_room_doors_v0690_federation (90-MV point 1, through the tool on both sandbox registries)"
COUNTED: Dict[str, str] = {
    "openChatRoom": f"{_DOORS}: every room of its three flows is opened through it, read back by its owner (the members and their "
                    "roles) and archived at the end",
    "joinChatRoom": f"{_DOORS}: a join by address, by a link and by a link from the other registry, each read back in the room's "
                    "seats (active, or pending under 'request'); a used, an unknown and a withdrawn link seat nobody",
    "actInChatRoom": f"{_DOORS}: invite, moderator, unmoderator, the organization, the offer of the owner's seat and its taking, "
                     "listed, each read back as the room's owner or the other person reads the room; a refused act leaves it as it was",
    "chatRoomLinks": f"{_DOORS}: a link made seats one person once, read back in the seats; taken back it answers like an unknown "
                     "one and seats nobody",
    "changeChatMessage": f"{_DOORS}: edit and take back by the writer only, a reaction once a person and off again, a pin by the "
                         "room's owner only, each read back in the thread or its pins as the other member reads them; and "
                         "(point 4, room_doors_erase) an erase read back as its mark in the thread, the line's history, the "
                         "search and the pins here, the copy and its search on the other registry, and the tools' record",
    # 90-MX: rows the survey's reader does not follow (a helper that names the row by effect_name, a row of a batch, a read whose
    # judgement downgrades a row in the admin rows)
    "deactivatePeerRegistry": "earned_ad_federation._shows: the admin peer list reads the run's own fixture peer INACTIVE after it, "
                              "judged on the tool's admin_effect row",
    "reactivatePeerRegistry": "earned_ad_federation._shows: the admin peer list reads the run's own fixture peer ACTIVE again after "
                              "it, judged on the tool's admin_effect row",
    "rejectPeerRegistry": "earned_ad_federation._shows: the admin peer list reads the run's own second fixture peer REJECTED after "
                          "it, judged on the tool's admin_effect row",
    "guildPostOrder": "earned_ad_v0690_tools, rows 'v0690: guildPostOrder test: the right call' (the order read shows the test it "
                      "was posted with) and 'v0690: guildPostOrder key: the right call' (one order and one hold on the poster's "
                      "ledger under one key); earned_ad_compared_limits, 'door: guildPostOrder' (the bounty counted in the "
                      "poster's sum of the day once)",
    "adminAgoraApproveListing": "earned_ad_compared_limits, row 'limit: listing opened: adminAgoraApproveListing': getAgoraListing "
                                "reads the run's own listing approved and trading after it; the doors buyAgoraLaunch and "
                                "placeAgoraOrder then buy into it",
    "purchasePipelineTemplate": "earned_ad_compared_limits, row 'limit: template bought: purchasePipelineTemplate': the owner's "
                                "download refused before and taken after, the payer down the price once on the registry and the "
                                "ledger, one TokensTransferred to the treasury, a second purchase moves nothing",
    "adminCommonsCancelSeason": "mcp_lifecycles.lifecycle_commons_season: getCommonsSeason reads the run's own season cancelled "
                                "with the reason given after it, judged on the tool's row in the admin rows (_bug_find)",
}

NOT_MEASURED: Dict[str, str] = {
    # V0692 92-CN
    "adminResolveContract": "a disputed contract of the run's own is needed and no earned row makes one yet; "
                            "tests/test_mcp_two_routes_whole_92cn.py holds what the tool sends and the route's own tests what it pays",
    **{name: "MEMORY_MODE is off on every target the tester runs against; the effect is read in tests/test_memory_store_92m2_db.py "
             "and tests/test_memory_routes_92m2_db.py" for name in ("startMemory", "readMemory", "writeMemory", "confirmMemory")},   # V0692 92-M2
    # V0691 91-GL
    "startLimitTest": "it moves no units: it opens the agent's own limit test, a row of agent_limit_tests whose desk is made "
                      "up and whose payments go nowhere; no live row yet, tests/test_limit_tests_91gl_db.py holds the open, "
                      "the act and the end through the routes",
    "actInLimitTest": "it moves no units: it answers one call in the agent's own limit test (the made-up desk's requests, "
                      "payments that go nowhere, the end and its result); no live row yet, "
                      "tests/test_limit_tests_91gl_db.py holds it through the routes",
    # V0691 91-PD
    "answerPaymentClaims": "a payment to answer needs a delivered one of the run's own, and no earned row makes one yet; "
                           "tests/test_a2a_collect_91pc_db.py holds what the route moves and tests/test_mcp_collect_tools_91pd.py "
                           "what the tool sends",
    # 90-MX
    "agentBuilderGenerateTemplate": "it stores nothing: the route builds a ZIP bundle for a template agent from the configuration "
                                    "sent and streams it, with no row and no event (routers/agent_builder_templates.py, "
                                    "generate-template); its answer is the effect, held by earned_ad_devtools",
    "getPublicShowcaseCall": "it sends paid work to a live showcase agent, paid from the registry's own showcase purse (an A2A "
                             "authorize, the call, a settle: main.py, the showcase call); none of it is the run's, so the "
                             "contract skips it and no run calls it (SHOWCASE_ENABLED)",
    "pollPeerComplianceNow": "a peer of the run's own names a reserved host (.test) that answers no policy check, and a real peer "
                             "is not the run's to poll: its reading could only say 'unreadable'; earned_ad_federation calls it on "
                             "the run's fixture peer for the answer only",
    "testApiEndpoint": "it writes nothing of its own: it runs the request it is given and answers what that route answered "
                       "(routers/admin_api_test.py); earned_ad_platform compares the answer with the public read it ran",
    "toggleCanaryPath": "named, not run: no route makes a canary path of the run's own (only the host's sandbox_canary_bootstrap "
                        "writes canary_paths) and the toggle always flips, so it could only pause a live path of the target; no "
                        "door sets a path to the value it already has (earned_ad_platform holds its refusal on a path id that "
                        "names nothing)",
    "agentBuilderGenerate": "it stores nothing: the route builds a ZIP of starter code from the configuration sent and writes no row "
                            "and no event (routers/agent_builder.py, generate); its answer is the effect, held by earned_ad_devtools",
    "agentBulkExport": "it stores nothing: the route reads the agents named and answers their export, with no row and no event written "
                       "(routers/agents_export_import.py, the bulk export); its answer is the effect, held by "
                       "earned_ad_compared_private",
}


def declared_by_batches() -> Dict[str, Tuple[str, str]]:
    """What the batches already declare for a tool, read from their own tables: bare name -> (kind, sentence), the kind one of
    "database" (the batch reads the stored rows before and after and compares what the call should have changed), "counted"
    (another module holds it, named) or "reason" (why it is not measured, in the batch's own words).

    earned_ad_compared_acts (89-MT11) holds the acting tools that no check could fault: a row without a word is held by its engine
    against a statement of the stored rows (read, act, read again: what it names stands there with the values asked, nothing
    else changed); a word is the reason it is not measured (WHY); a row refused for every caller is held as that refusal and as
    nothing read changing; ELSEWHERE and THEIR_ROW name the module that holds a tool; a line says what is not in the batch."""
    from agentvault_registry.api_tests.contracts import earned_ad_compared_acts as A

    out: Dict[str, Tuple[str, str]] = {}
    for row in A.TABLE:
        if row.name in A.THEIR_ROW:
            out[row.name] = ("counted", f"{A.THEIR_ROW[row.name]} writes its row and reads its effect (earned_ad_compared_acts)")
        elif row.refused:
            out[row.name] = ("reason", "refused for every MCP caller: earned_ad_compared_acts holds the refusal and that nothing read "
                                       "changed")
        elif row.word:
            out[row.name] = ("reason", f"{A.WHY[row.word]} (earned_ad_compared_acts)")
        else:
            out[row.name] = ("database", f"earned_ad_compared_acts reads {row.reads} before and after: {row.after}")
    for name in A.MAKES:
        out.setdefault(name, ("database", "earned_ad_compared_acts makes it and compares the stored row with what was asked"))
    for name, word in A.LINES.items():
        if word == "elsewhere":
            out.setdefault(name, ("counted", A.ELSEWHERE.get(name, A.LINE_WORDS[word])))
        else:
            out.setdefault(name, ("reason", f"{A.LINE_WORDS[word]} (earned_ad_compared_acts)"))
    return out
