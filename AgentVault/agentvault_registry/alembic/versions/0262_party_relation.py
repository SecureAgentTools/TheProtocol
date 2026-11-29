"""V0677 77-R1 (order gwo_23911e4fa4771b21685bab5a; DESIGN_2026-11-25_INHOUSE_WORK.md, part R1): the related-party answer on an order and a
contract, and the past computed from the books.

`guild_work_orders.party_relation` and `contracts.party_relation` (VARCHAR(24): same_developer, same_organization, unrelated, not_stated) with
`party_relation_basis` (JSONB: the rule, the reason code and what it rested on). The award and the contract accepts write them from now on
(services/related_party.py); this migration computes them for every order already awarded and every contract already agreed, with the SQL
twin of related_party.relate below (a real-Postgres test, tests/test_related_party_v0677_db.py, holds the two equal case by case). An order's
organizations are the ones recorded at its award (none recorded: none used, never guessed); a contract's are the agents' organizations as the
books hold them now, as the accept reads them. Each backfilled basis says `"computed": "backfill_0262"`. Nothing is refused, nothing moves.

Revision ID: 0262_party_relation
Revises: 0261_guild_order_model_usage
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0262_party_relation"
down_revision = "0261_guild_order_model_usage"
branch_labels = None
depends_on = None

# related_party.relate, as SQL: the first reason that holds, in the Python rule's order. The columns it reads:
#   p_known, p_dev, w_known, w_dev, has_payee, y_known, y_dev, payee_org_id, payee_org_owner, p_org, w_org, p_treasury_of
REASON_SQL = """CASE
  WHEN p_known AND p_dev IS NOT NULL AND w_known AND w_dev = p_dev THEN 'same_developer:worker'
  WHEN p_known AND p_dev IS NOT NULL AND has_payee AND y_known AND y_dev = p_dev THEN 'same_developer:payee'
  WHEN p_known AND p_dev IS NOT NULL AND payee_org_id IS NOT NULL AND payee_org_owner IS NOT NULL AND payee_org_owner = p_dev
       THEN 'same_developer:payee_org_owner'
  WHEN p_org IS NOT NULL AND w_org IS NOT NULL AND p_org = w_org THEN 'same_organization:org_at_award'
  WHEN p_treasury_of IS NOT NULL AND w_org IS NOT NULL AND w_org = p_treasury_of THEN 'same_organization:treasury_hires_its_member'
  WHEN p_treasury_of IS NOT NULL AND payee_org_id IS NOT NULL AND payee_org_id = p_treasury_of THEN 'same_organization:treasury_pays_its_org'
  WHEN payee_org_id IS NOT NULL AND p_org IS NOT NULL AND payee_org_id = p_org THEN 'same_organization:pays_the_posters_org'
  WHEN NOT p_known OR p_dev IS NULL THEN 'not_stated:poster_owner_unknown'
  WHEN NOT w_known OR w_dev IS NULL THEN 'not_stated:worker_homed_elsewhere'
  WHEN has_payee AND (NOT y_known OR y_dev IS NULL) THEN 'not_stated:payee_homed_elsewhere'
  ELSE 'unrelated:owners_differ'
END"""

ORDER_FACTS = """
SELECT o.id,
       pa.did IS NOT NULL AS p_known, pa.creator_developer_id AS p_dev,
       wa.did IS NOT NULL AS w_known, wa.creator_developer_id AS w_dev,
       (o.payee_did IS NOT NULL AND o.payee_did <> o.worker_did) AS has_payee,
       ya.did IS NOT NULL AS y_known, ya.creator_developer_id AS y_dev,
       o.payee_org_id, og.owner_id AS payee_org_owner,
       o.poster_org_at_award AS p_org, o.worker_org_at_award AS w_org,
       (SELECT t.id FROM organizations t WHERE t.treasury_agent_did = o.poster_did LIMIT 1) AS p_treasury_of
  FROM guild_work_orders o
  LEFT JOIN agents pa ON pa.did = o.poster_did
  LEFT JOIN agents wa ON wa.did = o.worker_did
  LEFT JOIN agents ya ON ya.did = o.payee_did AND o.payee_did <> o.worker_did
  LEFT JOIN organizations og ON og.id = o.payee_org_id
 WHERE o.worker_did IS NOT NULL AND o.party_relation IS NULL"""

CONTRACT_FACTS = """
SELECT c.id,
       pa.did IS NOT NULL AS p_known, pa.creator_developer_id AS p_dev,
       wa.did IS NOT NULL AS w_known, wa.creator_developer_id AS w_dev,
       (c.payee_did IS NOT NULL AND c.payee_did <> c.provider_did) AS has_payee,
       ya.did IS NOT NULL AS y_known, ya.creator_developer_id AS y_dev,
       c.payee_org_id, og.owner_id AS payee_org_owner,
       pa.organization_id AS p_org, wa.organization_id AS w_org,
       (SELECT t.id FROM organizations t WHERE t.treasury_agent_did = c.client_did LIMIT 1) AS p_treasury_of
  FROM contracts c
  LEFT JOIN agents pa ON pa.did = c.client_did
  LEFT JOIN agents wa ON wa.did = c.provider_did
  LEFT JOIN agents ya ON ya.did = c.payee_did AND c.payee_did <> c.provider_did
  LEFT JOIN organizations og ON og.id = c.payee_org_id
 WHERE c.provider_did IS NOT NULL AND c.party_relation IS NULL"""


def backfill_sql(table: str, facts: str) -> str:
    """The UPDATE that writes the answer, its reason and the backfill marker for every row the facts select."""
    return f"""
UPDATE {table} AS x
   SET party_relation = split_part(r.because, ':', 1),
       party_relation_basis = jsonb_build_object('rule', 'related_party/1', 'because', r.because, 'computed', 'backfill_0262')
  FROM (SELECT f.id, {REASON_SQL} AS because FROM ({facts}) AS f) AS r
 WHERE x.id = r.id"""


def upgrade() -> None:
    for table in ("guild_work_orders", "contracts"):
        op.add_column(table, sa.Column("party_relation", sa.String(24), nullable=True))
        op.add_column(table, sa.Column("party_relation_basis", postgresql.JSONB(), nullable=True))
    op.execute(backfill_sql("guild_work_orders", ORDER_FACTS))
    op.execute(backfill_sql("contracts", CONTRACT_FACTS))


def downgrade() -> None:
    for table in ("contracts", "guild_work_orders"):
        op.drop_column(table, "party_relation_basis")
        op.drop_column(table, "party_relation")
