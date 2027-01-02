"""80-TF (order gwo_96a9deabde3f976d7ba81441, 2026-11-29): a standup's kit images follow the version the kit publishes, and a plan
refuses an image the frame would start that this host does not hold.

Measured on this host: the provisioner's defaults name agentvault2-auditor:sovkit1 and theprotocol-directory:sovkit1, September builds
no longer here. Sandbox Gallery's standup without FRAME_TEST_AUDITOR_IMAGE / FRAME_TEST_DIRECTORY_IMAGE planned "ok" and then stopped at
compose up on a refused pull. The kit's latest.json names its version (1.0.0-beta.39) and theprotocol/auditor and theprotocol/directory
carry that tag; the kit's own frame-up.py sets both from it.

  * kit_image_defaults: images.theprotocol.cloud/theprotocol/<name>:<version> from the kit's latest.json; nothing from a missing file, no version, or a version
    that is not a plain version;
  * apply_kit_images: the kit's image for each setting the operator left unset, never over a setting given;
  * template_image_literals: the env template's outright FT_*_IMAGE lines, not a {{placeholder}}, not the speech sidecar (a profile-only
    service the standup does not start);
  * frame_image_problems: an image neither present nor pullable refuses; a pullable one is a warning; a present one is nothing;
  * the plan asks it, and the real run pulls and refuses before it writes anything (read in the source).
RED before: none of these exists, and the plan checked only the four release images.
"""
import importlib.util
import inspect
import json
import os
import types

HERE = os.path.dirname(os.path.abspath(__file__))
DRIVER_DIR = os.path.dirname(HERE)


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(DRIVER_DIR, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


drv = _load("standup_driver")


def _latest(tmp_path, body):
    p = tmp_path / "latest.json"
    p.write_text(json.dumps(body) if not isinstance(body, str) else body)
    return str(p)


def test_the_kit_images_follow_the_version_the_kit_publishes(tmp_path):
    p = _latest(tmp_path, {"version": "1.0.0-beta.39", "releases": []})
    assert drv.kit_image_defaults(p) == {"auditor": "images.theprotocol.cloud/theprotocol/auditor:1.0.0-beta.39",
                                         "directory": "images.theprotocol.cloud/theprotocol/directory:1.0.0-beta.39"}


def test_no_kit_version_names_no_image(tmp_path):
    assert drv.kit_image_defaults(str(tmp_path / "absent.json")) == {}
    assert drv.kit_image_defaults(_latest(tmp_path, "not json")) == {}
    assert drv.kit_image_defaults(_latest(tmp_path, {"releases": []})) == {}
    assert drv.kit_image_defaults(_latest(tmp_path, {"version": "1.0 ; rm -rf /"})) == {}
    assert drv.kit_image_defaults(_latest(tmp_path, {"version": ["1.0"]})) == {}


def test_a_setting_the_operator_gives_wins_and_an_unset_one_takes_the_kits():
    kit = {"auditor": "images.theprotocol.cloud/theprotocol/auditor:1.0.0-beta.39", "directory": "images.theprotocol.cloud/theprotocol/directory:1.0.0-beta.39"}
    ctx = types.SimpleNamespace(auditor_image="agentvault2-auditor:sovkit1", directory_image="theprotocol-directory:sovkit1")
    taken = drv.apply_kit_images(ctx, env={"FRAME_TEST_AUDITOR_IMAGE": "images.theprotocol.cloud/theprotocol/auditor:1.0.0-beta.38"}, kit=kit)
    assert ctx.auditor_image == "agentvault2-auditor:sovkit1"        # the provisioner already read the operator's setting
    assert ctx.directory_image == "images.theprotocol.cloud/theprotocol/directory:1.0.0-beta.39"
    assert taken == {"directory": "images.theprotocol.cloud/theprotocol/directory:1.0.0-beta.39"}
    ctx2 = types.SimpleNamespace(auditor_image="a", directory_image="d")
    assert drv.apply_kit_images(ctx2, env={}, kit={}) == {} and (ctx2.auditor_image, ctx2.directory_image) == ("a", "d")


def test_the_template_literals_are_the_outright_images_without_the_profile_only_one(tmp_path):
    t = tmp_path / "frame-test.env.tmpl"
    t.write_text("FT_OPA_IMAGE=openpolicyagent/opa:1.21.0\nFT_SPEECH_IMAGE=agentvault2-speech:speech1\n"
                 "FT_AUDITOR_IMAGE={{AUDITOR_IMAGE}}\n# FT_OLD_IMAGE=commented\nFT_PROM_IMAGE=prom/prometheus:v3.15.0\n")
    assert drv.template_image_literals(str(t)) == {"FT_OPA_IMAGE": "openpolicyagent/opa:1.21.0",
                                                   "FT_PROM_IMAGE": "prom/prometheus:v3.15.0"}


def test_the_real_template_names_the_kit_images_by_placeholder_and_the_speech_image_only_under_its_profile():
    lits = drv.template_image_literals()
    assert "FT_AUDITOR_IMAGE" not in lits and "FT_DIRECTORY_IMAGE" not in lits and "FT_SPEECH_IMAGE" not in lits
    assert lits, "the template names some images outright (OPA, Prometheus, Alertmanager, Grafana)"


def test_a_missing_image_refuses_a_pullable_one_is_said_a_present_one_is_nothing(tmp_path):
    t = tmp_path / "frame-test.env.tmpl"
    t.write_text("FT_OPA_IMAGE=openpolicyagent/opa:1.21.0\n")
    ctx = types.SimpleNamespace(auditor_image="agentvault2-auditor:sovkit1", directory_image="images.theprotocol.cloud/theprotocol/directory:x")
    present = {"openpolicyagent/opa:1.21.0"}.__contains__
    refusals, warnings = drv.frame_image_problems(ctx, present=present, pullable=drv._pullable, template_path=str(t))
    assert len(refusals) == 1 and "agentvault2-auditor:sovkit1" in refusals[0] and "the kit's auditor" in refusals[0]
    assert len(warnings) == 1 and "images.theprotocol.cloud/theprotocol/directory:x" in warnings[0]
    ok_r, ok_w = drv.frame_image_problems(ctx, present=lambda i: True, pullable=lambda i: False, template_path=str(t))
    assert (ok_r, ok_w) == ([], [])


def test_the_plan_asks_it_and_the_run_refuses_before_it_writes_anything():
    plan_src = inspect.getsource(drv)
    i = plan_src.index("ctx = build_ctx(args, int(time.time()), load_provisioner(args.registry_image))")   # 82-CA's loader
    assert "frame_image_problems(ctx)" in plan_src[i:i + 400]
    j = plan_src.index("    ctx = build_ctx(args, ts, prov)\n")
    block = plan_src[j:j + 800]
    assert "pull_missing(list(frame_images(ctx).values()))" in block
    assert block.index("pull_missing(") < block.index("generate_spire_x509pop_certs(")     # before the first thing it writes
    b = inspect.getsource(drv.build_ctx)
    assert "apply_kit_images(ctx)" in b and b.index("apply_kit_images(ctx)") < b.index("ctx.finalize_derivations()")
