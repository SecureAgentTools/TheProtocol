"""V0681 80-FT: the tag each suite puts on the Guild orders it posts.

V0681 80-F2 (routers/guild.FIXTURE_TAG_PREFIX): the board leaves out an order that carries `fixture:<suite>` in its
required_skills. The board is the console's list, the federation board other registries read, and the MCP list. The
order still opens by its id, so a suite reads, bids on, awards, cancels and settles it as before, and the tag gates no
bid (only §FIRMHIRE's `for-org:` tag does).

Every place a suite posts a real order passes one of these lists as required_skills;
tests/test_suite_orders_fixture_tag_v0681.py holds every such place to it.
"""
MCP_LIFECYCLE = ["fixture:mcp-lifecycle"]          # the MCP tester: its lifecycle and its earned contracts (80-F2's name)
FEDERATION_SUITE = ["fixture:federation-suite"]    # api_tests/federation_suite
