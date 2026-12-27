"""89-OP: a new operator of a frame starts with its network's switch list: the template names a profile, the standup writes
`production` for a network frame and none for a sandbox frame, and a peer row carries the parent's short name."""
import pathlib
import re
import types

from test_network_posture_83st import A, DRIVER, ENV, TPL, drv


def test_the_template_names_the_own_root_profile_and_carries_it_to_the_registry():
    assert re.search(r"^FT_REG_OPERATOR_SWITCH_PROFILE=own-root$", ENV, re.M)
    assert re.search(r"^\s+OPERATOR_SWITCH_PROFILE:\s*\$\{FT_REG_OPERATOR_SWITCH_PROFILE\}\s*$", TPL, re.M)


def test_the_standup_names_the_profile_per_kind_of_frame():
    assert drv.operator_profile_lines(A(posture="production")) == [("FT_REG_OPERATOR_SWITCH_PROFILE", "production")]
    assert drv.operator_profile_lines(A(posture="sandbox")) == [("FT_REG_OPERATOR_SWITCH_PROFILE", "")]
    assert drv.operator_profile_lines(A(posture="production", admin_accepted="1.4")) == []      # the kit keeps own-root
    assert drv.operator_profile_lines(A()) == []


def test_the_standup_applies_it_to_the_rendered_env():
    fn = DRIVER[DRIVER.index("def mutate_rendered("):]
    fn = fn[:fn.index("\ndef ", 1)]
    assert re.search(r"for k, v in operator_profile_lines\(args\):\n\s+env = upsert_env_line\(env, k, v\)", fn)


def test_the_parent_row_carries_the_short_name():
    assert '("BILATERAL_PEER_NAME", f\'"{args.name}"\')' in DRIVER
    assert "BILATERAL_PEER_NAME\", f'\"{args.frame_label}\"'" not in DRIVER
