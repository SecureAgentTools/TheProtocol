"""The version and dates of the published legal set, in one place.

§LEGALKIT (2026-09-20). Three copies of the Terms version used to exist (`config.TOS_VERSION`,
`fiat_onramp.CURRENT_TOS_VERSION`, `BecomeABacker.vue`) and the effective date lived only in the
frontend content module. Every reader now asks here; the frontend asks `GET /api/v1/legal/config`.

  DOCUMENTS_VERSION   the version stamped on every page of the suite
  PUBLISHED           the day this version was put on the platform (ISO date)
  EFFECTIVE           the day it takes effect for existing users (Terms § 10.2: at least 30 days after
                      publication for a material change; new registrations accept it at once)
  TERMS_EFFECTIVE, OPERATOR_TERMS_EFFECTIVE
                      the day the Terms, and the Federation Operator Terms, served now took effect or take effect
                      (V0683 83-GR: a set that changes neither keeps their dates; the re-acceptance and its notice
                      name each document's own version and date, never the set's)
"""
from __future__ import annotations

from ..config import settings

# Set 2.6 (V0667): the public code host (Terms 2.5 § 5.12; Privacy Policy §§ 3.8, 4.9; Software License Notice § 6). Terms § 10.2:
# it binds existing members 30 days after publication; whoever presses "Link repository account" accepts it at the press
# (services/repo_accounts). ONE pair of dates, the same in the console's content/legal/suiteV2.ts: the V0667 cut sets the
# publication day, the effective day is 30 days after it (tests/test_legal_set_26_v0667.py). Set 2.5: published 2026-10-04,
# effective 2026-11-03.
# Set 2.7 (V0674): the regulator role (Federation Operator Terms 1.3 § 4.4 and § 4.11; Terms 2.6 § 5.13; Privacy Policy 2.5 § 4.11; Risk Notice 2.4 § 9). Existing members and
# operators accept the Terms and the Operator Terms again 30 days after publication. PROVISIONAL pair, the V0674 cut sets the publication day (tests/test_legal_set_27_v0674.py).
# Set 2.6: published 2026-11-17, effective 2026-12-17.
# Set 2.8 (V0683): the Privacy Policy 2.6 alone (§ 4.11: an audit grant's ledger reads, the question each read asks, the parties outside the grant
# unnamed). Nobody accepts anything again: the Terms and the Federation Operator Terms keep their versions and their dates (set 2.7's). The Privacy
# Policy takes effect on publication: the day V0683 goes to production (set at the V0683 cut; tests/test_legal_set_28_v0683.py). Set 2.7: published 2026-11-26,
# effective 2026-12-26.
# Set 2.9 (V0686; the operator wording was written for V0685 and held): the Terms 2.7 (§ 3.6) and the Risk Notice 2.5 (§ 5, fourth item), one sentence: the platform is
# not a safety function and does not replace a hardware emergency stop, a safety-rated stop or a machine's safety controller; and the Federation Operator Terms 1.4 (§§ 2.1, 2.3, 2.4, 4.4, 4.6 and 8: who issues which licence and who sets its price, the frame's own trust
# root, an operator within its frame's limits, the fee values the network fixes, hosting apart from the licence) and the Software License Notice 2.6 (§ 4).
# Existing members accept the Terms again and operators accept the Operator Terms again 30 days after publication (Terms § 10.2, Operator Terms § 12.1); the Risk Notice and
# the Software License Notice take effect on publication. The pair of the V0686 cut: published 2026-12-21 (the production day the release is planned for) and effective 2027-01-20, 30 days
# after it (tests/test_legal_set_29_v0685.py); the production runner refuses to start on a day later than the publication day. Set 2.8: published and effective 2026-12-09.
DOCUMENTS_VERSION = "2.9"
PUBLISHED = "2026-12-21"
EFFECTIVE = "2027-01-20"
EFFECTIVE_LABEL = "20 January 2027"

# The documents people accept, each with its own day (the Terms 2.7 and the Federation Operator Terms 1.4 both came with set 2.9).
TERMS_EFFECTIVE = "2027-01-20"
TERMS_EFFECTIVE_LABEL = "20 January 2027"
OPERATOR_TERMS_EFFECTIVE = "2027-01-20"
OPERATOR_TERMS_EFFECTIVE_LABEL = "20 January 2027"

# Set 2.4 (2026-09-30) changed only the Federation Operator Terms (1.2) materially: DOCUMENTS_VERSION moved, so every
# account holding an operator relationship accepts them again; the Terms stay at 2.3 and are not asked again.
# The Terms carry their own version so the acceptance record names the document a person read.
TOS_VERSION = settings.TOS_VERSION
# The set in which the Terms took the version served (Terms 2.7 came with set 2.9). The daily notice's first pass under per-document marks
# compares it with the set this registry last announced (services/security_notices). Move it with TOS_VERSION.
TERMS_SET_VERSION = "2.9"

# Set 2.5 (2026-10-04) changed only the Terms (2.4: membership instead of staking, the commons, AGORA in the frame's
# Unit): every account accepts the Terms again at its next login. The Federation Operator Terms did not change, so an
# operator's acceptance stays keyed to the set they last changed in (2.4) and is not asked again. Move this only when
# the Operator Terms themselves change (set 2.7: 1.3; set 2.9: 1.4).
OPERATOR_TERMS_SET_VERSION = "2.9"

# Documents that ask for an acceptance, and the version each is currently served at.
ACCEPTABLE_DOCUMENTS = {
    "terms": TOS_VERSION,
    "operators": OPERATOR_TERMS_SET_VERSION,
    "age18": "1",
}


def current_version(document: str) -> str | None:
    return ACCEPTABLE_DOCUMENTS.get(document)
