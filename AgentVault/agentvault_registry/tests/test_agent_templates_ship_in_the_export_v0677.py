"""V0677 77-FK: every agent template the two builders render ships in the OSS export, so a frame kit can build every bundle.

The export (the stack's scripts/distribution/oss_export.py, its NEVER list) leaves out by name every file called .env,
.env.*, *.secret or *.secret.* unless its ALLOW_EVEN_IF_NEVER list names it. A template named that way is in this repository
and in the registry's own image, but missing from the frame kit's registry: frame kits 1.0.0-beta.38 and beta.39 lacked
common_zkp/dotenv.secret.example.j2, so their ZKP agent bundle could not be built. The template is
common_zkp/dotenv_secret.example.j2 now; the bundle still names the file .env.secret.example.
EXPORT_DROPS is the export's name rules for a single file; when the export gains a name rule, it is added here.
"""
from __future__ import annotations

import fnmatch
from pathlib import Path

from agentvault_registry.routers import agent_builder_templates as abt

EXPORT_DROPS = (".env", ".env.*", "*.secret", "*.secret.*")


def _dropped(name: str) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in EXPORT_DROPS)


def test_no_agent_template_carries_a_name_the_export_drops():
    templates = [p for p in abt.TEMPLATE_ROOT.rglob("*") if p.is_file()]
    assert len(templates) > 20, "the template folder was not found"
    dropped = sorted(str(p.relative_to(abt.TEMPLATE_ROOT)) for p in templates if _dropped(p.name))
    assert not dropped, f"the export would leave these out, so a frame kit could not render them: {dropped}"


def test_the_zkp_secret_example_template_is_the_renamed_one_and_the_builder_renders_it():
    assert (abt.COMMON_ZKP_DIR / "dotenv_secret.example.j2").is_file()
    assert not (abt.COMMON_ZKP_DIR / "dotenv.secret.example.j2").exists()
    src = Path(abt.__file__).read_text(encoding="utf-8")
    assert '_render(env, "dotenv_secret.example.j2", ctx)' in src and "dotenv.secret.example.j2" not in src


def test_the_rule_catches_the_old_name_and_not_the_new_one():
    assert _dropped("dotenv.secret.example.j2") and _dropped(".env.example") and _dropped("token.secret")
    assert not _dropped("dotenv_secret.example.j2") and not _dropped("dotenv.example.j2")
