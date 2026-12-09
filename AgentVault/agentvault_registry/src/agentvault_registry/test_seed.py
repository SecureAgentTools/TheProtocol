"""
OWL29/P8.26g: Test Sandbox Seed Data (Developer Accounts Only)
===============================================================
Creates deterministic DEVELOPER accounts for the API Tester sandbox.
Runs once at container startup after Alembic migration.

IMPORTANT: This seed ONLY creates admin + developer accounts via SQL INSERT.
Agent onboarding MUST happen via the API after the server is running:
  → Run: python test_proper_onboard.py (from project root)
  → Uses bootstrap token → /onboard/create_agent → fund → stake
  → This ensures agents exist in BOTH registry DB and TEG layer

P8.26g Discovery: Previous seed did SQL INSERT for agents directly into the
registry agents table. This created "ghost" agents that existed in the registry
but NOT in the TEG layer — causing 404s on all TEG endpoints (reputation,
balance, transfer, disputes). The fix is proper API onboarding.

Usage: PYTHONPATH=/app/src python -m agentvault_registry.test_seed

Sandbox account passwords come from the ENVIRONMENT, never from this file
(2026-07-29). They used to be hardcoded literals, which meant a public checkout
published working ADMIN credentials for every deployment that runs this seed —
and the frame-test template had already carried two of them onto an
internet-facing frame. Set these in the deployment env (they live in
.env.production, which is not committed):

  SANDBOX_ADMIN_PASSWORD       -> admin@test.sandbox               (is_admin)
  SANDBOX_DEVELOPER_PASSWORD   -> developer@test.sandbox
  SANDBOX_TUTORIAL_PASSWORD    -> tutorial-admin@theprotocol.cloud (is_admin)
  SANDBOX_NON_ADMIN_PASSWORD   -> non_admin_dev@test.sandbox

Any unset variable gets a RANDOM password that is never logged (set the
variable to use that account). A random value is deliberately preferred over
a convenient default: a default in source is the bug this replaced.

An account that already exists keeps its stored password while its variable is unset (V0683 83-SM, 83-SN): a new random
one at every boot would lock out whoever holds the stored one. With the variable set, a stored hash that does not verify it
is rewritten (the anonymized `!deleted!` state included). The two non-admin fixtures follow this rule (ensure_developer_fixture).

Agent credentials are generated dynamically by test_proper_onboard.py
and saved to sessionlogs2026/ONBOARDED_AGENTS.json
"""

import asyncio
import logging
import secrets
import sys
import os

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import select
from agentvault_registry.core.log_identity import email_for_log   # V0653 (am) item 7: no address in a log

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("test_seed")

# ===== SANDBOX TEST CREDENTIALS (passwords from the ENVIRONMENT) =====
# 2026-07-29: these were hardcoded literals. That published working ADMIN
# credentials in every checkout, and the frame-test template had already seeded
# two of them onto an internet-facing frame. See the module docstring.

def _seed_password(env_name: str, account: str) -> str:
    """Password for a seeded sandbox account: the env's, or a random one nobody is told.

    Deliberately no in-source default: a default IS the vulnerability this
    replaced. The value is never logged (§TESTBED 2026-09-19: the random one
    used to be written into the container log, and the first seed logged the
    env-supplied ones too; a log is read by more people and kept longer than a
    secrets file). Set the variable to log in as the account.
    """
    v = os.environ.get(env_name)
    if v:
        return v
    generated = secrets.token_urlsafe(18) + "aA1!"
    logger.warning(
        f"[test_seed] {env_name} is not set: a new {account} row gets a random password that is not "
        f"logged (an existing row keeps its stored password); set {env_name} to log in as it"
    )
    return generated


TEST_ADMIN = {
    "name": "Test Admin",
    "email": "admin@test.sandbox",
    "password": _seed_password("SANDBOX_ADMIN_PASSWORD", "admin@test.sandbox"),
    "is_admin": True,
    "is_verified": True,
}

TEST_DEVELOPER = {
    "name": "Test Developer",
    "email": "developer@test.sandbox",
    "password": _seed_password("SANDBOX_DEVELOPER_PASSWORD", "developer@test.sandbox"),
    "is_admin": False,
    "is_verified": True,
}

TUTORIAL_ADMIN = {
    "name": "Tutorial Developer",
    "email": "tutorial-admin@theprotocol.cloud",
    "password": _seed_password("SANDBOX_TUTORIAL_PASSWORD", "tutorial-admin@theprotocol.cloud"),
    "is_admin": True,
    "is_verified": True,
}

# §pass73 task B (2026-05-26): dedicated non-admin fixture for MCP-tester F.1.
# Fresh email to avoid collision with `developer@test.sandbox` which has been
# soft-deleted (anonymized hashed_password) in some sandbox states by prior
# anonymize-test flows. Ensured on each boot by ensure_developer_fixture (V0683 83-SN): created
# when missing; the password is rewritten only when SANDBOX_NON_ADMIN_PASSWORD is set and the
# stored hash does not verify it (the `!deleted!` marker included); the flags are put back.
NON_ADMIN_DEV = {
    "name": "Non-Admin MCP Tester Fixture",
    "email": "non_admin_dev@test.sandbox",
    "password": _seed_password("SANDBOX_NON_ADMIN_PASSWORD", "non_admin_dev@test.sandbox"),
    "is_admin": False,
    "is_verified": True,
}


async def ensure_developer_fixture(db, spec, env_name):
    """A non-admin sandbox fixture (developer@test.sandbox, non_admin_dev@test.sandbox): present, verified, non-admin, and logging in with the env's password.

    V0683 83-SM. It used to be created only by the first seed, behind "admin@test.sandbox exists -> skip": a frame whose admin
    was there already never got the account (sbx-beta had no row at all) and a frame whose env password moved never got the
    new one (sbx-alpha's login failed from 2026-11-30; both were fixed by hand on 2026-12-05/06). The MCP tester logs in as it
    for its second non-admin principal, so every run lost that coverage in silence.
    V0683 83-SN: non_admin_dev follows the same rule. It rewrote its password at every boot instead (to a random one nobody is
    told while SANDBOX_NON_ADMIN_PASSWORD is unset, which it is on sbx-alpha and sbx-beta), so the seed could not be switched on there.

    Created when missing (with the env's password, or a random one nobody is told). An existing row has its password rewritten
    ONLY when `env_name` is set and the stored hash does not verify it: with the variable unset the seed would invent a random
    password every boot and lock out whoever holds the stored one. Never logs a password. The caller commits.
    Returns "created", "healed", "unchanged" or "kept" (an existing row, the variable unset)."""
    from sqlalchemy import select as _select
    from agentvault_registry.models import Developer
    from agentvault_registry.security import hash_password, verify_password

    row = (await db.execute(_select(Developer).where(Developer.email == spec["email"]))).scalar_one_or_none()
    if row is None:
        db.add(Developer(name=spec["name"], email=spec["email"], hashed_password=hash_password(spec["password"]),
                         is_admin=spec["is_admin"], is_verified=spec["is_verified"]))
        await db.flush()
        return "created"
    changed = False
    if os.environ.get(env_name):
        # verify_password is False for any hash it cannot read (an anonymized account's "!deleted!" marker, an empty value) and never raises
        stored_ok = bool(row.hashed_password) and verify_password(spec["password"], row.hashed_password)
        if not stored_ok:
            row.hashed_password = hash_password(spec["password"])
            changed = True
    if bool(row.is_admin) != bool(spec["is_admin"]):
        row.is_admin = spec["is_admin"]
        changed = True
    if bool(row.is_verified) != bool(spec["is_verified"]):
        row.is_verified = spec["is_verified"]
        changed = True
    if changed:
        await db.flush()
        return "healed"
    return "unchanged" if os.environ.get(env_name) else "kept"


async def seed():
    """Seed the test database with admin + developer accounts. Idempotent."""
    
    from agentvault_registry.config import settings
    from agentvault_registry.models import Developer
    from agentvault_registry.security import hash_password
    
    database_url = settings.DATABASE_URL
    logger.info(f"Seeding database: {database_url[:50]}...")
    
    engine = create_async_engine(database_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    
    async with async_session() as db:
        # ─── §pass73 task B, V0683 83-SN: always ensure NON_ADMIN_DEV, even when the rest of the seed is idempotently
        #     skipped, by the rule the developer fixture follows (ensure_developer_fixture): created when missing; an
        #     existing row's password rewritten only when SANDBOX_NON_ADMIN_PASSWORD is set and the stored hash does not
        #     verify it (the anonymized `!deleted!` state included); the flags put back. It used to rewrite the password
        #     at EVERY boot, to a random value nobody is told when the variable is unset, which locked out whoever held
        #     the stored one. It stays the first row of a fresh seed (the ids keep their order).
        non_admin_outcome = await ensure_developer_fixture(db, NON_ADMIN_DEV, "SANDBOX_NON_ADMIN_PASSWORD")
        await db.commit()
        logger.info(f"  ✓ Non-admin fixture {email_for_log(NON_ADMIN_DEV['email'])}: {non_admin_outcome}")

        # ─── Idempotent check ───
        existing = await db.execute(
            select(Developer).where(Developer.email == TEST_ADMIN["email"])
        )
        if existing.scalar_one_or_none():
            # V0683 83-SM: "skipping" must not skip the second fixture; see ensure_developer_fixture
            outcome = await ensure_developer_fixture(db, TEST_DEVELOPER, "SANDBOX_DEVELOPER_PASSWORD")
            await db.commit()
            logger.info(f"✓ Test DB already seeded (admin exists) — skipping the rest; developer fixture: {outcome}.")
            await engine.dispose()
            return
        
        # ─── Create Admin Account ───
        admin = Developer(
            name=TEST_ADMIN["name"],
            email=TEST_ADMIN["email"],
            hashed_password=hash_password(TEST_ADMIN["password"]),
            is_admin=TEST_ADMIN["is_admin"],
            is_verified=TEST_ADMIN["is_verified"],
        )
        db.add(admin)
        await db.flush()
        logger.info(f"  ✓ Created admin: {email_for_log(admin.email)} (id={admin.id})")
        
        # ─── Create Developer Account ───
        outcome = await ensure_developer_fixture(db, TEST_DEVELOPER, "SANDBOX_DEVELOPER_PASSWORD")
        logger.info(f"  ✓ Developer fixture {email_for_log(TEST_DEVELOPER['email'])}: {outcome}")
        
        # ─── Create Tutorial Admin Account ───
        tutorial = Developer(
            name=TUTORIAL_ADMIN["name"],
            email=TUTORIAL_ADMIN["email"],
            hashed_password=hash_password(TUTORIAL_ADMIN["password"]),
            is_admin=TUTORIAL_ADMIN["is_admin"],
            is_verified=TUTORIAL_ADMIN["is_verified"],
        )
        db.add(tutorial)
        await db.flush()
        logger.info(f"  ✓ Created tutorial admin: {email_for_log(tutorial.email)} (id={tutorial.id})")
        
        # ─── Commit developer accounts ───
        await db.commit()
        logger.info("✓ Test DB seeded with developer accounts!")
        # the accounts, never their passwords (§TESTBED 2026-09-19: these three lines printed them)
        logger.info(f"  Admin:     {email_for_log(TEST_ADMIN['email'])}")
        logger.info(f"  Developer: {email_for_log(TEST_DEVELOPER['email'])}")
        logger.info(f"  Tutorial:  {email_for_log(TUTORIAL_ADMIN['email'])}")
        logger.info("")
        logger.info("  Sandbox Sentinel will be onboarded via API after server starts.")
    
    await engine.dispose()


if __name__ == "__main__":
    logger.info("═══ OWL29/P8.26g Test Sandbox Seed (Dev Accounts Only) ═══")
    asyncio.run(seed())
    logger.info("═══ Seed complete ═══")
