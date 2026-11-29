"""V0676 76-BK: registry_card_assets takes the regulator binding's kind.

PUT /api/v1/admin/federation/regulator-binding (V0673 73-R2) stores the authority's binding of a regulator frame as a registry_card_assets row of kind
'regulator'. Migration 0141's check allows only 'icon' and 'avatar', so on every migrated registry the store answered 409 INTEGRITY_ERROR (found by the
regulator rehearsal 73-R3b). This widens the check to the three kinds the routes write. Idempotent: the check is dropped if present and added again.

The downgrade restores 0141's check and REFUSES while a binding is stored: the old check would refuse that row, and dropping a regulator frame's
binding is not a migration's call (delete it first, DELETE /api/v1/admin/federation/regulator-binding, then downgrade).

Revision ID: 0260_card_asset_kind_regulator
Revises: 0259_developer_admin_regulator
"""
from alembic import op
from sqlalchemy import text

revision = "0260_card_asset_kind_regulator"
down_revision = "0259_developer_admin_regulator"
branch_labels = None
depends_on = None

_KINDS_NOW = "('icon','avatar','regulator')"
_KINDS_BEFORE = "('icon','avatar')"


def _set_check(kinds: str) -> None:
    bind = op.get_bind()
    bind.execute(text("ALTER TABLE registry_card_assets DROP CONSTRAINT IF EXISTS ck_registry_card_assets_kind"))
    bind.execute(text(f"ALTER TABLE registry_card_assets ADD CONSTRAINT ck_registry_card_assets_kind CHECK (kind IN {kinds})"))


def upgrade() -> None:
    _set_check(_KINDS_NOW)


def downgrade() -> None:
    n = op.get_bind().execute(text("SELECT count(*) FROM registry_card_assets WHERE kind = 'regulator'")).scalar()
    if n:
        raise RuntimeError(f"0260 downgrade refused: this registry stores a regulator binding ({n} row of kind 'regulator' in registry_card_assets), "
                           "which the old check would refuse. Remove it first (DELETE /api/v1/admin/federation/regulator-binding), then downgrade.")
    _set_check(_KINDS_BEFORE)
