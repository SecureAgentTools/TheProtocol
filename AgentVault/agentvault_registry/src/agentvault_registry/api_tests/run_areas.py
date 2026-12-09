"""Run the MCP tester's lifecycle flow for some AREAS only, as easily as the whole flow (V0670 70-T4; the tester's half of the maintainer's room seq 6338).

The tester runs inside the registry it tests, so this is run there:

    docker exec -w /app -e PYTHONPATH=/app/src <registry container> python -m agentvault_registry.api_tests.run_areas --areas 5,6 [--out result.json]
    ... run_areas --list                 the areas and their lifecycles
    ... run_areas --areas 5,6 --dry      the areas and the lifecycles they would run, nothing run

It is the console route's own flow (TestFlowMcpLifecycle: its setup, the lifecycle phase narrowed to the areas by MCP_LIFECYCLE_AREAS, the contract sweep after it,
the same verdict values) and prints, per area, the rows healthy, failed and not measured, then the flow's verdict line (api_tests/contracts/lifecycle_areas.py).
Exit 0 when the run finished with no failed row in the named areas and no failed count in the flow's verdict; 1 when a row failed, in the named areas or
outside them: the flow's setup and its contract sweep run whole, so a failed row there fails a whole run and fails a scoped run too, and the run says how many
failed rows lie outside the named areas (V0682 82-SR's follow-up); 2 when the run did not finish or the areas are wrong. Never prints a credential."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

from agentvault_registry.api_tests.contracts import lifecycle_areas as A


def listing() -> str:
    lines = ["areas (id: name: lifecycles):"]
    for a in A.AREAS:
        lines.append(f"  {a.id}: {a.name}: {', '.join(a.lifecycles)}")
    return "\n".join(lines)


async def _run_flow(areas_text: str) -> Dict[str, Any]:
    os.environ[A.ENV_NAME] = areas_text
    from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
    base = os.environ.get("API_TEST_TARGET_URL", "http://localhost:8000")
    tester = F.TestFlowMcpLifecycle(base_url=base)
    await tester.setup()
    try:
        return await tester.test_mcp_lifecycle_flow(None)
    finally:
        if hasattr(tester, "teardown"):
            await tester.teardown()


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--areas", default="all", help="area ids, comma-separated (default: all)")
    ap.add_argument("--list", action="store_true", help="print the areas and exit")
    ap.add_argument("--dry", action="store_true", help="print what would run and exit")
    ap.add_argument("--out", default="", help="write the flow's whole result (JSON) here")
    a = ap.parse_args(argv)
    if a.list:
        print(listing())
        return 0
    try:
        ids = A.parse_areas(a.areas)
    except ValueError as exc:
        print(f"areas: {exc}", file=sys.stderr)
        return 2
    from agentvault_registry.api_tests.contracts.mcp_lifecycles import LIFECYCLES
    try:
        run = A.selected(LIFECYCLES, ",".join(ids))
    except ValueError as exc:
        print(f"areas: {exc}", file=sys.stderr)
        return 2
    held = {lc["name"] for lc in LIFECYCLES}
    absent = [n for n in A.lifecycle_names(ids) if n not in held]
    print(f"areas {', '.join(ids)}: {len(run)} lifecycles" + (f" (named by the map, not in this image: {', '.join(absent)})" if absent else ""), flush=True)
    for lc in run:
        print(f"  {A.area_of(lc['name'])}: {lc['name']}")
    if a.dry:
        return 0
    t0 = time.time()
    try:
        result = asyncio.run(_run_flow(",".join(ids)))
    except Exception as exc:  # noqa: BLE001
        print(f"the flow did not finish: {type(exc).__name__}: {str(exc)[:300]}", file=sys.stderr)
        return 2
    if not isinstance(result, dict) or not result.get("results"):
        print("the flow returned no rows", file=sys.stderr)
        return 2
    if a.out:
        with open(a.out, "w") as fh:
            json.dump({"areas": ids, "elapsed": round(time.time() - t0, 1), "result": result}, fh, default=str)
    print()
    print(A.render_report(result, ids, target=os.environ.get("API_TEST_TARGET_URL", "http://localhost:8000")))
    by_area = A.rows_by_area(result, ids)
    in_areas = sum(1 for rows in by_area.values() for r in rows if r[0] == A.FAILED)
    counted = _verdict_failed(result)
    if counted > in_areas:
        print(f"the verdict counts failed={counted} and the areas' rows {in_areas} failed: at least {counted - in_areas} failed row(s) are outside the named "
              "areas (the flow's setup and contract sweep run whole, as in a whole run), and they fail this run as they fail a whole run")
    return 1 if (in_areas or counted) else 0


def _verdict_failed(result: Dict[str, Any]) -> int:
    """The failed count of the flow's verdict (its flow values, the number the verdict line prints); 0 when it states none as a number."""
    value = (result.get("flow_values") or {}).get("failed")
    if isinstance(value, bool):
        return 0
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


if __name__ == "__main__":
    sys.exit(main())
