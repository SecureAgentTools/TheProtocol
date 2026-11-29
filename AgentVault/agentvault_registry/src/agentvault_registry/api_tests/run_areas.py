"""Run the MCP tester's lifecycle flow for some AREAS only, as easily as the whole flow (V0670 70-T4; the tester's half of the maintainer's room seq 6338).

The tester runs inside the registry it tests, so this is run there:

    docker exec -w /app -e PYTHONPATH=/app/src <registry container> python -m agentvault_registry.api_tests.run_areas --areas 5,6 [--out result.json]
    ... run_areas --list                 the areas and their lifecycles
    ... run_areas --areas 5,6 --dry      the areas and the lifecycles they would run, nothing run

It is the console route's own flow (TestFlowMcpLifecycle: its setup, the lifecycle phase narrowed to the areas by MCP_LIFECYCLE_AREAS, the contract sweep after it,
the same verdict values) and prints, per area, the rows healthy, failed and not measured, then the flow's verdict line (api_tests/contracts/lifecycle_areas.py).
Exit 0 when the run finished with no failed row in the named areas and no failed count in the flow's verdict; 1 when a row of the areas failed; 2 when the run
did not finish or the areas are wrong. Never prints a credential."""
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
    failed = sum(1 for rows in by_area.values() for r in rows if r[0] == A.FAILED)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
