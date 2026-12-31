"""91-PA: the agent file an operator's kit carries lets a locked-out agent read its parent's identity again.

SPIRE 1.15.3, measured with three throwaway containers: an agent whose own copy of the authorities has ended stays locked out
even with a fresh trust-bundle.crt; with rebootstrap_mode = "auto" the same agent, file and restart signs in again. Beside
insecure_bootstrap the same version refuses to start.
"""
import re

from agentvault_registry.services.operator_provisioner import generate_agent_conf


def _agent_block(text: str) -> str:
    return re.search(r"^agent \{\n(.*?)^\}", text, re.S | re.M).group(1)


def test_an_operators_agent_reads_the_trust_file_again(tmp_path):
    generate_agent_conf("acme", str(tmp_path))
    block = _agent_block((tmp_path / "spire" / "agent.conf").read_text())
    lines = [line.strip() for line in block.splitlines()]
    assert 'rebootstrap_mode = "auto"' in lines
    assert 'trust_bundle_path = "/opt/spire/conf/trust-bundle.crt"' in lines
    assert "insecure_bootstrap" not in block
