# SPDX-License-Identifier: Apache-2.0
"""A script in place of the harness: it starts no session. What it was asked stands in the file KEEPER_WORLD names."""
import json
import os
import sys


def main():
    path = os.environ["KEEPER_WORLD"]
    with open(path) as f:
        world = json.load(f)
    command, env = sys.argv[1], os.environ
    if command == "list":
        if world.get("list_fails"):
            return 1
        print(json.dumps(world["sessions"]))
        if env.get("KEEPER_HAND") is not None:     # the keeper reports: which windows' records it asked for
            world["hand_asked"] = json.loads(env["KEEPER_HAND"])
            with open(path, "w") as f:
                json.dump(world, f)
        return 0
    if command == "usage":
        said = world["usage"]
        print(json.dumps(said) if isinstance(said, dict) else f"{said} percent of the week")
        return 0
    if command == "start":
        with open(env["KEEPER_BRIEF"]) as f:
            brief = f.read()
        world["started"].append({k: env.get(k) for k in ("KEEPER_ROLE", "KEEPER_NAME", "KEEPER_FOLDER", "KEEPER_MODEL")})
        world["started"][-1].update(brief=brief, env={k: v for k, v in env.items() if k.startswith("KEEPER_")})
        short = f"s{len(world['started'])}"
        if not world.get("silent_start"):
            world["sessions"].append({"id": short, "name": env["KEEPER_NAME"], "state": "working", "tokens": 1000,
                                      "window_open": False, "usage": {"new": 1, "written": 2, "read": 3, "answers": 4}})
            if world.get("by_model"):       # as Claude Code lists them: counts for each model, none at the start
                world["sessions"][-1].update(models={}, helper_models={})
        print(f"started\n{short}")
    elif command == "stop":
        world["stopped"].append(env["KEEPER_ID"])
        if not world.get("stop_ignored"):
            for session in world["sessions"]:
                if session["id"] == env["KEEPER_ID"]:
                    session["state"] = "stopped"
    elif command == "tell":
        world["told"].append([env["KEEPER_ID"], env["KEEPER_TEXT"]])
    with open(path, "w") as f:
        json.dump(world, f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
