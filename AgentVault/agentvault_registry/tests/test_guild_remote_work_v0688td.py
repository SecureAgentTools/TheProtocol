"""V0688 88-TD part 1: how a registry is named in the record of a relayed bid (services/guild_remote_work.host_key): the same registry however its address is written."""
from agentvault_registry.services.guild_remote_work import TITLE_MAX, _cut, host_key


def test_a_registry_is_the_same_registry_however_its_address_is_written():
    assert host_key("https://Alpha.Example.net:8443/") == host_key("alpha.example.net") == host_key("http://alpha.example.net") == "alpha.example.net"
    assert host_key(None) == "" and host_key("") == ""


def test_text_from_the_other_network_is_cut():
    assert TITLE_MAX == 200 and len(_cut("x" * 900, TITLE_MAX)) == 200 and _cut(None, TITLE_MAX) is None
