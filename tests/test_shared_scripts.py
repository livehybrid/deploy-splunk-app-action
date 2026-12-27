"""Unit tests for the scripts behind the composite actions (splunk-versions, app-package).

The verify tests build their own tarballs and read results back through tarfile and
configparser directly, never through stamp_app_version.py, so a stamp bug cannot make
the verify tests agree with it.
"""
import configparser
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import splunk_versions  # noqa: E402
import stamp_app_version  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "TA-selftest"


# ---------------------------------------------------------------- splunk-versions

HUB = ["10.6.2.5", "10.6.2", "10.6.1", "10.6.0", "10.6.2.5-rhel9", "10.6.2-rhel9",
       "10.4", "10.4.6", "10.4.5", "10.4-rhel9", "10.40.1", "latest"]


def test_exact_floating_tag_is_preferred():
    assert splunk_versions.resolve("10.4", HUB) == "10.4"


def test_missing_floating_tag_resolves_to_newest_patch_never_dot_zero():
    # Splunk publishes no 10.6 tag; 10.6 must mean the newest 10.6 image.
    assert splunk_versions.resolve("10.6", HUB) == "10.6.2.5"


def test_other_minor_lines_and_variants_do_not_match():
    assert splunk_versions.resolve("10.4", ["10.40.1", "10.4-rhel9"]) is None
    assert splunk_versions.resolve("10.8", HUB) is None


def write_cfg(tmp_path, **over):
    cfg = {"floor": "10.4", "test": ["10.4", "10.6"], "splunkbase": ["10.6", "10.5", "10.4"],
           "fallback_images": {"10.4": "10.4.6", "10.6": "10.6.2.5"}}
    cfg.update(over)
    p = tmp_path / "v.json"
    p.write_text(json.dumps(cfg))
    return p


@pytest.mark.parametrize("over", [
    {"floor": "10.2"},                                  # floor not tested
    {"test": ["10.2", "10.4", "10.6"]},                 # tests below the floor
    {"splunkbase": ["10.4", "10.5", "10.6"]},           # not newest first
    {"splunkbase": ["10.6", "10.5", "10.4", "10.3"]},   # claims below the floor
    {"splunkbase": ["10.8", "10.6", "10.5", "10.4"]},   # claims above what is tested
])
def test_inconsistent_version_files_are_refused(tmp_path, over):
    with pytest.raises(SystemExit):
        splunk_versions.load(write_cfg(tmp_path, **over))


def test_the_shipped_file_is_consistent():
    cfg = splunk_versions.load(ROOT / "splunk-versions.json")
    assert cfg["floor"] in cfg["test"]


def run_versions(tmp_path, *args):
    out = tmp_path / "out"
    env = {**os.environ, "GITHUB_OUTPUT": str(out)}
    subprocess.run([sys.executable, str(SCRIPTS / "splunk_versions.py"), *args], check=True, env=env,
                   capture_output=True, text=True)
    return dict(line.split("=", 1) for line in out.read_text().splitlines())


def test_outputs_from_offline_tags(tmp_path):
    tags = tmp_path / "tags.json"
    tags.write_text(json.dumps({"10.4": HUB, "10.6": HUB}))
    got = run_versions(tmp_path, str(write_cfg(tmp_path)), "--offline-tags", str(tags))
    assert json.loads(got["matrix"]) == ["10.4", "10.6"]
    assert got["splunkbase"] == "10.6,10.5,10.4"
    assert got["floor"] == "10.4" and got["newest"] == "10.6"
    assert json.loads(got["images"]) == {"10.4": "10.4", "10.6": "10.6.2.5"}
    assert json.loads(got["runners"]) == {"10.4": "ubuntu-24.04", "10.6": "ubuntu-24.04"}


def test_runner_per_version(tmp_path):
    tags = tmp_path / "tags.json"
    tags.write_text(json.dumps({"10.4": HUB, "10.6": HUB}))
    cfg = write_cfg(tmp_path, runners={"default": "ubuntu-24.04", "10.4": "ubuntu-22.04"})
    got = run_versions(tmp_path, str(cfg), "--offline-tags", str(tags))
    assert json.loads(got["runners"]) == {"10.4": "ubuntu-22.04", "10.6": "ubuntu-24.04"}


@pytest.mark.parametrize("runners", [{"10.4": "ubuntu-22.04"}, {"default": "x", "10.2": "y"}])
def test_bad_runner_maps_are_refused(tmp_path, runners):
    with pytest.raises(SystemExit):
        splunk_versions.load(write_cfg(tmp_path, runners=runners))


def test_splunkbase_list_for_the_publish_workflow(tmp_path):
    r = subprocess.run([sys.executable, str(SCRIPTS / "splunk_versions.py"), str(write_cfg(tmp_path)), "--splunkbase"],
                       capture_output=True, text=True, check=True)
    assert r.stdout == "10.6,10.5,10.4\n"
    bad = write_cfg(tmp_path, splunkbase=["10.6", "10.5", "10.4", "10.3"])
    r = subprocess.run([sys.executable, str(SCRIPTS / "splunk_versions.py"), str(bad), "--splunkbase"],
                       capture_output=True, text=True)
    assert r.returncode != 0 and not r.stdout


def test_unreachable_hub_uses_the_fallback(tmp_path):
    got = run_versions(tmp_path, str(write_cfg(tmp_path)), "--resolve", "10.6",
                       "--offline-tags", str(tmp_path / "missing.json"))
    assert got == {"image": "10.6.2.5"}


# ---------------------------------------------------------------- stamp

def read_conf(path):
    c = configparser.ConfigParser(interpolation=None, strict=False)
    c.read(path)
    return c


def test_stamp_replaces_versions_and_build_keeping_the_rest(tmp_path):
    app = tmp_path / "TA-selftest"
    shutil.copytree(FIXTURE, app)
    stamp_app_version.main(str(app), "2.3.4+abc1234", "20304")
    raw = (app / "default" / "app.conf").read_text()
    c = read_conf(app / "default" / "app.conf")
    assert c["launcher"]["version"] == c["id"]["version"] == "2.3.4+abc1234"
    assert c["install"]["build"] == "20304"
    assert c["install"]["is_configured"] == "0" and c["package"]["id"] == "TA-selftest"
    assert raw.startswith("# Fixture for the shared actions' self-test.")
    m = json.loads((app / "app.manifest").read_text())
    assert m["info"]["id"]["version"] == "2.3.4+abc1234"
    # Only info.id.version: a dependency's version is not the app's.
    assert m["dependencies"]["some_dependency"]["version"] == "9.9.9"


def test_stamp_adds_missing_keys_and_stanzas(tmp_path):
    app = tmp_path / "TA-bare"
    (app / "default").mkdir(parents=True)
    (app / "default" / "app.conf").write_text("[launcher]\nauthor = x\n\n[ui]\nlabel = y\n")
    stamp_app_version.main(str(app), "1.0.0+1234567", "10000")
    c = read_conf(app / "default" / "app.conf")
    assert c["launcher"]["version"] == "1.0.0+1234567" and c["launcher"]["author"] == "x"
    assert c["id"]["version"] == "1.0.0+1234567"
    assert c["install"]["build"] == "10000"
    assert c["ui"]["label"] == "y"


def test_stamp_refuses_a_non_numeric_build(tmp_path):
    app = tmp_path / "TA-selftest"
    shutil.copytree(FIXTURE, app)
    with pytest.raises(SystemExit):
        stamp_app_version.main(str(app), "1.0.0+1234567", "1.0.0")


# ---------------------------------------------------------------- verify

@pytest.fixture()
def repo(tmp_path):
    """A throwaway git repo so the verify script's own git calls have a HEAD."""
    r = tmp_path / "repo"
    r.mkdir()
    git = ["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    (r / "f").write_text("x")
    subprocess.run(git + ["add", "f"], check=True)
    subprocess.run(git + ["commit", "-q", "-m", "c"], check=True)
    sha = subprocess.run(["git", "-C", str(r), "rev-parse", "--short", "HEAD"], capture_output=True,
                         text=True, check=True).stdout.strip()
    return r, sha


def make_tarball(repo_dir, name, app_conf, manifest_version=None, top=None, extra=None):
    src = repo_dir / "src" / (top or "TA-selftest")
    (src / "default").mkdir(parents=True)
    (src / "default" / "app.conf").write_text(app_conf)
    if manifest_version is not None:
        (src / "app.manifest").write_text(json.dumps({"info": {"id": {"version": manifest_version}}}))
    for rel, text in (extra or {}).items():
        (src / rel).write_text(text)
    out = repo_dir / name
    with tarfile.open(out, "w:gz") as t:
        t.add(src, arcname=src.name)
    return out


def conf(version, build):
    return f"[launcher]\nversion = {version}\n\n[id]\nversion = {version}\n\n[install]\nbuild = {build}\n"


def verify(repo_dir, tarball, app="TA-selftest", **env):
    e = {**os.environ, "REF": "refs/heads/feature", "BRANCH_VERSION": "1.0.0", **env}  # pinned: the default is describe
    return subprocess.run([sys.executable, str(SCRIPTS / "verify_package.py"), str(tarball), app],
                          cwd=repo_dir, env=e, capture_output=True, text=True)


def test_verify_accepts_a_correct_branch_package(repo):
    r, sha = repo
    v = f"1.0.0+{sha}"
    t = make_tarball(r, f"TA-selftest-{v}.tar.gz", conf(v, "10000"), v)
    res = verify(r, t)
    assert res.returncode == 0, res.stdout + res.stderr


def test_verify_accepts_a_correct_tag_package(repo):
    r, sha = repo
    v = f"2.13.7+{sha}"
    t = make_tarball(r, f"TA-selftest-{v}.tar.gz", conf(v, "21307"), v)
    res = verify(r, t, REF="refs/tags/v2.13.7")
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.parametrize("case", ["build", "launcher", "manifest", "name", "top", "no-manifest"])
def test_verify_rejects_each_wrong_field(repo, case):
    r, sha = repo
    v = f"2.13.7+{sha}"
    good_conf, mv, name, top = conf(v, "21307"), v, f"TA-selftest-{v}.tar.gz", None
    if case == "build":
        good_conf = conf(v, "1")
    elif case == "launcher":
        good_conf = good_conf.replace(f"[launcher]\nversion = {v}", "[launcher]\nversion = 0.0.1", 1)
    elif case == "manifest":
        mv = "0.0.1"
    elif case == "name":
        name = "TA-selftest.tar.gz"
    elif case == "top":
        top = "TA-other"
    elif case == "no-manifest":
        mv = None
    t = make_tarball(r, name, good_conf, mv, top=top)
    res = verify(r, t, REF="refs/tags/v2.13.7")
    assert res.returncode != 0, f"{case}: verify passed a wrong package\n{res.stdout}"


@pytest.mark.parametrize("build,ok", [("1795718226", True), ("", False), ("0", False), ("1.0", False)])
def test_verify_keep_scheme_needs_a_positive_integer_build(repo, build, ok):
    r, sha = repo
    v = f"1.0.0+{sha}"
    t = make_tarball(r, f"TA-selftest-{v}.tar.gz", conf(v, build), v)
    assert (verify(r, t, BUILD_SCHEME="keep").returncode == 0) is ok
    assert verify(r, t).returncode != 0  # derived wants 10000


def test_stamp_keep_leaves_the_build_alone(tmp_path):
    app = tmp_path / "TA-selftest"
    shutil.copytree(FIXTURE, app)
    stamp_app_version.main(str(app), "1.2.3+abc1234", "keep")
    c = read_conf(app / "default" / "app.conf")
    assert c["install"]["build"] == "1" and c["id"]["version"] == "1.2.3+abc1234"


def test_verify_require_python(repo):
    r, sha = repo
    v = f"1.0.0+{sha}"
    inputs = "[foo]\npython.required = 3.13\npython.version = python3\n\n[foo://x]\ninterval = 1\n"
    restmap = "[script:h]\nhandlertype = python\n"
    t = make_tarball(r, f"TA-selftest-{v}.tar.gz", conf(v, "10000"), v,
                     extra={"default/inputs.conf": inputs, "default/restmap.conf": restmap})
    res = verify(r, t, REQUIRE_PYTHON="3.13")
    assert res.returncode != 0 and "restmap.conf [script:h]" in res.stderr, res.stderr
    assert "inputs.conf" not in res.stderr
    assert verify(r, t).returncode == 0


PERSIST = ("[script:{n}]\nmatch = /x/{n}\nscript = {n}.py\nscripttype = persist\nhandler = {n}.H\n"
           "passPayload = true\n{extra}\n")
PINNED = "python.version = python3\npython.required = 3.13\n"


def test_verify_require_python_covers_persistent_script_stanzas(repo):
    """A persistent [script:...] handler has no handlertype, so it used to pass with
    python.required missing (splunk_kv_downloader run 52032711842)."""
    r, sha = repo
    v = f"1.0.0+{sha}"

    def run(name, restmap):
        shutil.rmtree(r / "src", ignore_errors=True)
        t = make_tarball(r, f"TA-selftest-{v}.tar.gz", conf(v, "10000"), v,
                         extra={"default/restmap.conf": restmap})
        return verify(r, t, REQUIRE_PYTHON="3.13")

    ok = PERSIST.format(n="good", extra=PINNED)
    # Positive control: a pinned persistent handler passes, so the failures below are the pin.
    res = run("ok", ok)
    assert res.returncode == 0, res.stdout + res.stderr
    for extra, why in (("", "nothing pinned"),
                       ("python.version = python3\n", "python.required missing"),
                       ("python.required = 3.13\n", "python.version missing"),
                       ("python.version = python3\npython.required = 3.9,3.13\n", "a different python.required")):
        res = run("bad", ok + PERSIST.format(n="bad", extra=extra))
        assert res.returncode != 0, f"persistent stanza with {why} passed"
        assert "restmap.conf [script:bad] lacks python.required" in res.stderr, res.stderr
        assert "[script:good]" not in res.stderr, res.stderr


def test_verify_require_python_leaves_non_python_restmap_stanzas_alone(repo):
    r, sha = repo
    v = f"1.0.0+{sha}"
    restmap = ("[script:shell]\nmatch = /x/sh\nscript = run.sh\n\n"
               "[expose:thing]\npattern = thing\nmethods = GET\n\n"
               "[admin:notpython]\nmatch = /y\nmembers = z\n\n"
               + PERSIST.format(n="good", extra=PINNED))
    t = make_tarball(r, f"TA-selftest-{v}.tar.gz", conf(v, "10000"), v, extra={"default/restmap.conf": restmap})
    res = verify(r, t, REQUIRE_PYTHON="3.13")
    assert res.returncode == 0, res.stdout + res.stderr


# ---------------------------------------------------------------- check_vendored_python

import check_vendored_python  # noqa: E402


def dist(lib, name, version, requires_python=None, tags=("py3-none-any",)):
    info = lib / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    if requires_python:
        meta += f"Requires-Python: {requires_python}\n"
    (info / "METADATA").write_text(meta)
    (info / "WHEEL").write_text("Wheel-Version: 1.0\n" + "".join(f"Tag: {t}\n" for t in tags))


def run_check(app, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / "check_vendored_python.py"), str(app), *args],
                          capture_output=True, text=True)


def test_vendored_pure_python_for_the_runtime_passes(tmp_path):
    lib = tmp_path / "TA-x" / "lib"
    dist(lib, "requests", "2.34.2", ">=3.10")
    dist(lib, "splunk-sdk", "3.0.1", ">=3.13")
    dist(lib, "protobuf", "6.33.6", ">=3.9", tags=("cp39-abi3-manylinux2014_x86_64",))
    (lib / "google" / "_upb").mkdir(parents=True)
    (lib / "google" / "_upb" / "_message.abi3.so").write_bytes(b"\x7fELF")
    res = run_check(tmp_path / "TA-x")
    assert res.returncode == 0, res.stderr
    assert "requests 2.34.2 (lib)" in res.stdout and "3 vendored distribution(s)" in res.stdout


def test_nothing_vendored_passes(tmp_path):
    (tmp_path / "viz" / "appserver").mkdir(parents=True)
    assert run_check(tmp_path / "viz").returncode == 0


@pytest.mark.parametrize("built_on", ["3.9", "3.11", "3.14"])
def test_compiled_extension_for_another_python_fails(tmp_path, built_on):
    nodot = built_on.replace(".", "")
    lib = tmp_path / "TA-x" / "lib"
    (lib / "grpc" / "_cython").mkdir(parents=True)
    (lib / "grpc" / "_cython" / f"cygrpc.cpython-{nodot}-x86_64-linux-gnu.so").write_bytes(b"\x7fELF")
    res = run_check(tmp_path / "TA-x")
    assert res.returncode == 1 and f"compiled for Python {built_on}" in res.stderr, res.stderr


def test_wheel_tag_for_another_python_fails_even_without_a_tagged_file(tmp_path):
    lib = tmp_path / "TA-x" / "lib"
    dist(lib, "grpcio", "1.80.1", ">=3.9", tags=("cp39-cp39-manylinux2014_x86_64",))
    res = run_check(tmp_path / "TA-x")
    assert res.returncode == 1 and "cp39-cp39-manylinux2014_x86_64" in res.stderr, res.stderr


def test_os_dependent_libraries_are_checked_too(tmp_path):
    third = tmp_path / "TA-x" / "lib" / "3rdparty" / "linux" / "x86_64" / "python39" / "nacl"
    third.mkdir(parents=True)
    (third / "_sodium.abi3.so").write_bytes(b"\x7fELF")
    (third.parent / "_cffi_backend.cpython-39-x86_64-linux-gnu.so").write_bytes(b"\x7fELF")
    res = run_check(tmp_path / "TA-x")
    assert res.returncode == 1 and "python39/_cffi_backend" in res.stderr, res.stderr


def test_requires_python_excluding_the_runtime_fails(tmp_path):
    lib = tmp_path / "TA-x" / "lib"
    dist(lib, "future-only", "1.0", ">=3.14")
    dist(lib, "old-only", "1.0", "<3.10")
    res = run_check(tmp_path / "TA-x")
    assert res.returncode == 1 and "future-only" in res.stderr and "old-only" in res.stderr, res.stderr
    # On a 3.9 runtime old-only is fine and future-only still is not.
    res39 = run_check(tmp_path / "TA-x", "--runtime", "3.9")
    assert "old-only" not in res39.stderr and "future-only" in res39.stderr


def test_warn_mode_reports_without_failing(tmp_path):
    lib = tmp_path / "TA-x" / "lib"
    dist(lib, "grpcio", "1.80.1", ">=3.9", tags=("cp39-cp39-manylinux2014_x86_64",))
    res = run_check(tmp_path / "TA-x", "--mode", "warn")
    assert res.returncode == 0 and "::warning::" in res.stdout


# ---------------------------------------------------------------- rest handler names
# Read back through configparser and the directory listing, never through the script.

COLLISION = ROOT / "tests" / "fixtures" / "rest-collision"
NAMES = SCRIPTS / "namespace_rest_handlers.py"


def run_names(root, mode):
    return subprocess.run([sys.executable, str(NAMES), str(root), "--mode", mode],
                          capture_output=True, text=True)


def handlerfiles(app):
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.read(app / "default" / "restmap.conf")
    return {s: cp[s]["handlerfile"] for s in cp.sections() if s.startswith("admin_external:")}


@pytest.fixture
def two_apps(tmp_path):
    out = tmp_path / "output"
    for a in ("TA-selftest-alpha", "TA-selftest-beta"):
        shutil.copytree(COLLISION / a, out / a)
    return out


def test_fixture_apps_collide_before_the_fix(two_apps):
    # Positive control: the shared name the self-test depends on is really shared.
    a, b = (handlerfiles(two_apps / x) for x in ("TA-selftest-alpha", "TA-selftest-beta"))
    assert set(a.values()) == set(b.values()) == {"selftest_whoami.py"}


def test_namespace_gives_each_app_its_own_handler_file(two_apps):
    res = run_names(two_apps, "namespace")
    assert res.returncode == 0, res.stdout + res.stderr
    names = {}
    for app in sorted(two_apps.iterdir()):
        (stanza, f), = handlerfiles(app).items()
        names[app.name] = f
        # The restmap points at a file that exists, and the old one is gone.
        assert sorted(p.name for p in (app / "bin").iterdir()) == [f]
    assert names == {"TA-selftest-alpha": "TA-selftest-alpha_selftest_whoami.py",
                     "TA-selftest-beta": "TA-selftest-beta_selftest_whoami.py"}
    # The rest of restmap.conf is untouched.
    for app in two_apps.iterdir():
        before = (COLLISION / app.name / "default" / "restmap.conf").read_text().splitlines()
        after = (app / "default" / "restmap.conf").read_text().splitlines()
        assert [l for l in before if not l.startswith("handlerfile")] == \
               [l for l in after if not l.startswith("handlerfile")]


def test_namespace_uses_the_ucc_rest_root(two_apps):
    app = two_apps / "TA-selftest-alpha"
    gc = app / "appserver" / "static" / "js" / "build"
    gc.mkdir(parents=True)
    (gc / "globalConfig.json").write_text(json.dumps({"meta": {"restRoot": "ta_selftest_alpha"}}))
    assert run_names(app, "namespace").returncode == 0
    assert list(handlerfiles(app).values()) == ["ta_selftest_alpha_selftest_whoami.py"]
    assert (app / "bin" / "ta_selftest_alpha_selftest_whoami.py").exists()


def test_already_namespaced_handlers_are_left_alone(two_apps):
    app = two_apps / "TA-selftest-alpha"
    conf = app / "default" / "restmap.conf"
    conf.write_text(conf.read_text().replace("selftest_whoami.py", "ta_selftest_alpha_rh_x.py"))
    (app / "bin" / "selftest_whoami.py").rename(app / "bin" / "ta_selftest_alpha_rh_x.py")
    before = conf.read_text()
    res = run_names(app, "namespace")
    assert res.returncode == 0 and conf.read_text() == before
    assert sorted(p.name for p in (app / "bin").iterdir()) == ["ta_selftest_alpha_rh_x.py"]


def test_require_fails_and_changes_nothing(two_apps):
    before = {p: p.read_bytes() for p in two_apps.rglob("*") if p.is_file()}
    res = run_names(two_apps, "require")
    assert res.returncode == 1 and res.stdout.count("::error::") == 2, res.stdout
    assert {p: p.read_bytes() for p in two_apps.rglob("*") if p.is_file()} == before


def test_off_changes_nothing(two_apps):
    before = {p: p.read_bytes() for p in two_apps.rglob("*") if p.is_file()}
    assert run_names(two_apps, "off").returncode == 0
    assert {p: p.read_bytes() for p in two_apps.rglob("*") if p.is_file()} == before


def test_a_handler_imported_by_another_module_is_refused(two_apps):
    app = two_apps / "TA-selftest-alpha"
    (app / "bin" / "helper.py").write_text("from selftest_whoami import WhoAmI\n")
    res = run_names(app, "namespace")
    assert res.returncode == 1 and "imported by bin/helper.py" in res.stdout, res.stdout
    assert (app / "bin" / "selftest_whoami.py").exists()
    assert list(handlerfiles(app).values()) == ["selftest_whoami.py"]


def test_one_file_behind_two_stanzas_is_renamed_once(two_apps):
    app = two_apps / "TA-selftest-alpha"
    conf = app / "default" / "restmap.conf"
    conf.write_text(conf.read_text() + "\n[admin_external:ta_selftest_alpha_other]\nhandlertype = python\n"
                    "handlerfile = selftest_whoami.py\nhandleractions = list\n")
    assert run_names(app, "namespace").returncode == 0
    assert set(handlerfiles(app).values()) == {"TA-selftest-alpha_selftest_whoami.py"}
    assert len(handlerfiles(app)) == 2


def test_other_stanzas_keep_their_handlerfile(two_apps):
    app = two_apps / "TA-selftest-alpha"
    conf = app / "default" / "restmap.conf"
    conf.write_text(conf.read_text() + "\n[script:legacy]\nhandlerfile = selftest_whoami.py\n")
    assert run_names(app, "namespace").returncode == 0
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.read(conf)
    assert cp["script:legacy"]["handlerfile"] == "selftest_whoami.py"


def test_the_composite_action_runs_the_namespace_step_by_default():
    text = (ROOT / "action.yml").read_text()
    default = re.search(r"\n  rest-handler-names:\n(?:    .*\n)+?    default: (\S+)", text)
    assert default and default.group(1) == "namespace"
    step = text[text.index("REST handler files are namespaced to the app"):]
    step = step[:step.index("\n      - name:")]
    assert "MODE: ${{ inputs.rest-handler-names }}" in step
    assert 'scripts/namespace_rest_handlers.py" output --mode "$MODE"' in step
    # Before packaging, which moves output/<app> away.
    assert text.index("REST handler files are namespaced") < text.index("Generate Package tarball")
    assert text.index("Generate app with ucc-gen") < text.index("REST handler files are namespaced")


# ---------------------------------------------------------------- app-package rename step

PKG = ROOT / "app-package" / "action.yml"
STEP_NAME = "REST handler files are namespaced to the app"


def step_block(path, name):
    """The raw text of one composite step, found by name."""
    text = path.read_text()
    assert f"- name: {name}" in text, f"{path} has no step named {name!r}"
    block = text[text.index(f"- name: {name}"):]
    nxt = block.find("\n    - name:", 1)
    return block[:nxt] if nxt != -1 else block


def run_package_rename_step(app, mode="namespace"):
    """Run the app-package step's own shell exactly as the runner would, on one app dir."""
    block = step_block(PKG, STEP_NAME)
    script = block[block.index("run: ") + 5:].strip()
    env = {**os.environ, "GITHUB_ACTION_PATH": str(ROOT / "app-package"), "APP_DIR": str(app), "MODE": mode}
    if "if: inputs.rest-handler-names != 'off'" in block and mode == "off":
        return None
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)


@pytest.fixture
def ucc_app(tmp_path):
    app = tmp_path / "stage" / "TA-demo"
    (app / "bin").mkdir(parents=True)
    (app / "default").mkdir()
    (app / "bin" / "ucc_settings_list_handler.py").write_text("# handler\n")
    (app / "default" / "app.conf").write_text("[id]\nname = TA-demo\n")
    (app / "default" / "restmap.conf").write_text(
        "[admin_external:ta_demo_settings]\nhandlertype = python\n"
        "handlerfile = ucc_settings_list_handler.py\nhandleractions = list\n")
    gc = app / "appserver" / "static" / "js" / "build"
    gc.mkdir(parents=True)
    (gc / "globalConfig.json").write_text(json.dumps({"meta": {"restRoot": "ta_demo"}}))
    return app


def test_app_package_renames_the_rest_handler(ucc_app):
    res = run_package_rename_step(ucc_app)
    assert res is not None and res.returncode == 0, (res and res.stdout + res.stderr)
    new = "ta_demo_ucc_settings_list_handler.py"
    assert handlerfiles(ucc_app) == {"admin_external:ta_demo_settings": new}
    assert sorted(p.name for p in (ucc_app / "bin").iterdir()) == [new]


def test_app_package_rename_off_leaves_the_app_alone(ucc_app):
    assert run_package_rename_step(ucc_app, "off") is None  # step is skipped
    assert handlerfiles(ucc_app) == {"admin_external:ta_demo_settings": "ucc_settings_list_handler.py"}
    assert [p.name for p in (ucc_app / "bin").iterdir()] == ["ucc_settings_list_handler.py"]


def test_app_package_rename_require_fails_without_renaming(ucc_app):
    res = run_package_rename_step(ucc_app, "require")
    assert res.returncode != 0
    assert [p.name for p in (ucc_app / "bin").iterdir()] == ["ucc_settings_list_handler.py"]


def test_app_package_rename_runs_before_tarball_and_verify():
    text = PKG.read_text()
    default = re.search(r"\n  rest-handler-names:\n(?:    .*\n)+?    default: (\S+)", text)
    assert default and default.group(1) == "namespace"
    i = text.index(f"- name: {STEP_NAME}")
    assert i < text.index("- name: Generate package tarball") < text.index("- name: Verify package metadata")
    assert 'namespace_rest_handlers.py" "$APP_DIR" --mode "$MODE"' in step_block(PKG, STEP_NAME)
    assert "MODE: ${{ inputs.rest-handler-names }}" in step_block(PKG, STEP_NAME)


# ---------------------------------------------------------------- branch-version default

@pytest.mark.parametrize("path", ["app-version", "app-package"])
def test_branch_version_defaults_to_describe(path):
    text = (ROOT / path / "action.yml").read_text()
    m = re.search(r"\n  branch-version:\n(?:    .*\n)+?    default: \"?(\S+?)\"?\n", text)
    assert m and m.group(1) == "describe"


def tag_repo(r, tag):
    git = ["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(git + ["tag", tag], check=True)
    (r / "g").write_text("y")
    subprocess.run(git + ["add", "g"], check=True)
    subprocess.run(git + ["commit", "-q", "-m", "d"], check=True)


def test_verify_defaults_to_describe_when_branch_version_is_unset(repo):
    r, _ = repo
    tag_repo(r, "v3.4.5")
    sha = subprocess.run(["git", "-C", str(r), "log", "-1", "--format=%h"], capture_output=True,
                         text=True, check=True).stdout.strip()
    v = f"3.4.5+{sha}"  # describe = the last v* tag only (--abbrev=0), one commit past it
    t = make_tarball(r, f"TA-selftest-{v}.tar.gz", conf(v, "30405"), v)
    env = {k: val for k, val in os.environ.items() if k != "BRANCH_VERSION"}
    res = subprocess.run([sys.executable, str(SCRIPTS / "verify_package.py"), str(t), "TA-selftest"],
                         cwd=r, env={**env, "REF": "refs/heads/feature"}, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
