"""V0674 74-TH (the ask of work room seq 1141; 73-R1's findings): the standup driver stops naming the retired Hetzner frame, and stops pinning IMAGE_TAG.

A default that names a frame that is gone is read by the next standup as that frame: the admin address, the labels, the website, the description.
Now the frame's own name is required, every label is derived from it, a production standup passes its own first-administrator address, the trust
domain and the public URL have no default, and IMAGE_TAG (which beats the image's own constant on the card) is written only when the caller named it.
"""
import importlib.util
import json
import pathlib

import pytest

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("standup_driver_identity", HERE.parent / "standup_driver.py")
drv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drv)

NEW = ["--name", "rosa", "--trust-domain", "rosa.example.org", "--public-url", "https://rosa.example.org",
       "--es-public-url", "https://rosa-es.example.org", "--ticker", "ROS"]


def parse(*extra, base=NEW):
    return drv.build_parser().parse_args(list(base) + list(extra))


def test_the_name_is_required_not_defaulted_to_the_retired_frame():
    with pytest.raises(SystemExit):
        drv.build_parser().parse_args(["--trust-domain", "x.example.org", "--public-url", "https://x.example.org"])


def test_no_derived_value_of_a_new_frame_names_hetzner():
    a = parse()
    blob = json.dumps({k: v for k, v in vars(a).items()}, default=str).lower()
    assert "hetzner" not in blob, [k for k, v in vars(a).items() if "hetzner" in json.dumps(v, default=str).lower()]
    assert a.frame_label == "Rosa" and a.admin_email == "admin@rosa.dev" and a.admin_name == "Rosa Admin"
    assert a.currency_name == "Rosa Token" and a.operator_label == "Rosa" and a.website == ""
    assert a.description.startswith("Rosa")


def test_a_hyphenated_name_gives_a_readable_label():
    assert parse(base=["--name", "nw-sandbox", "--trust-domain", "t.example.org", "--public-url", "https://t.example.org"]).frame_label == "Nw Sandbox"


def test_what_the_caller_states_wins():
    a = parse("--frame-label", "Rosa Regulator", "--admin-email", "official@rosa.example.org", "--website", "https://rosa.example.org")
    assert (a.frame_label, a.admin_email, a.website) == ("Rosa Regulator", "official@rosa.example.org", "https://rosa.example.org")
    assert a.admin_name == "Rosa Regulator Admin"


def test_a_production_standup_without_its_own_address_is_refused():
    a = parse("--posture", "production")
    assert a.admin_email is None
    assert any("--admin-email is required for a production standup" in r for r in drv.validate_args(a))
    b = parse("--posture", "production", "--admin-email", "official@rosa.example.org")
    assert not any("--admin-email is required" in r for r in drv.validate_args(b))


def test_a_sandbox_standup_defaults_to_the_names_own_address():
    a = parse("--posture", "sandbox")
    assert a.admin_email == "admin@rosa.dev"
    assert not any("--admin-email is required" in r for r in drv.validate_args(a))


def test_a_new_standup_without_a_trust_domain_or_public_url_is_refused_but_a_resume_is_not():
    base = ["--name", "rosa", "--es-public-url", "https://rosa-es.example.org", "--ticker", "ROS"]
    refusals = drv.validate_args(drv.build_parser().parse_args(base))
    assert any(r.startswith("--trust-domain is required") for r in refusals) and any(r.startswith("--public-url is required") for r in refusals)
    resume = drv.validate_args(drv.build_parser().parse_args(base + ["--resume-stack-dir", "/nonexistent"]))
    assert not any("is required: a frame names its own" in r for r in resume)


def test_image_tag_is_written_only_when_the_caller_named_it():
    a = parse()
    a.image_tag = "TheProtocolReleaseV0674"
    a.image_tag_pinned = False            # the standup derived it from the image's constant: not a pin
    assert drv._image_tag_pin(a) == []
    a.image_tag_pinned = True             # --image-tag given by the caller
    assert drv._image_tag_pin(a) == [("IMAGE_TAG", "TheProtocolReleaseV0674")]
    delattr(a, "image_tag_pinned")        # args built without main(): no pin
    assert drv._image_tag_pin(a) == []


def test_main_marks_the_pin_before_it_derives_the_tag():
    src = (HERE.parent / "standup_driver.py").read_text()
    i = src.index("args.image_tag_pinned = bool(args.image_tag)")
    j = src.index("args.image_tag = (_bundled_tag_of_image(args.registry_image)")
    assert i < j, "the caller's own --image-tag must be recorded before the derived default fills it"
