#!/usr/bin/env python3
"""Verify a packaged Splunk app tarball against the version this ref should carry.

usage: verify_package.py <tarball> <app-id>
env:   REF (default GITHUB_REF), BRANCH_VERSION (default "describe", or a fixed version),
       REQUIRE_MANIFEST (default true), REQUIRE_PYTHON (e.g. 3.13; empty skips),
       BUILD_SCHEME (derived: build must be MAJ*10000+MIN*100+PATCH; keep: any positive integer)

The expected version is recomputed here from the ref and git, never read from the step that
stamped the package: a verify that reads the stamp's own variables agrees with its bugs.
"""
import configparser
import json
import os
import re
import subprocess
import sys
import tarfile

ENV = os.environ


def git(*a):
    return subprocess.run(["git", *a], capture_output=True, text=True).stdout.strip()


def expected_version():
    ref = ENV.get("REF") or ENV.get("GITHUB_REF", "")
    short = git("log", "-1", "--format=%h")
    if ref.startswith("refs/tags/v"):
        base = ref[len("refs/tags/v"):]
    elif (ENV.get("BRANCH_VERSION") or "describe") == "describe":
        d = git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*.[0-9]*.[0-9]*", "HEAD")
        base = d[1:] if d.startswith("v") else f"0.0.0-g{short}"
    else:
        base = ENV["BRANCH_VERSION"]
    nums = re.split(r"[-+]", base)[0].split(".")
    maj, mn, pat = (int(x) for x in (nums + ["0"])[:3])
    return f"{base}+{short}", str(maj * 10000 + mn * 100 + pat)


def parse(raw):
    c = configparser.ConfigParser(interpolation=None, strict=False)
    c.optionxform = str
    c.read_string(raw)
    return c


def main(path, app):
    want, want_build = expected_version()
    bad = []
    with tarfile.open(path) as tar:
        roots = sorted({n.split("/")[0] for n in tar.getnames()})

        def read(n):
            try:
                return tar.extractfile(f"{app}/{n}").read().decode()
            except (KeyError, AttributeError):
                return None

        app_conf, manifest_raw = read("default/app.conf"), read("app.manifest")
        pyconfs = {n: read(f"default/{n}") for n in ("inputs.conf", "restmap.conf")}
    if roots != [app]:
        bad.append(f"tarball top level is {roots}, want [{app!r}]")
    if os.path.basename(path) != f"{app}-{want}.tar.gz":
        bad.append(f"tarball name {os.path.basename(path)}, want {app}-{want}.tar.gz")
    if app_conf is None:
        sys.exit(f"{path}: no {app}/default/app.conf")
    c = parse(app_conf)
    got = {"launcher.version": c.get("launcher", "version", fallback=None),
           "id.version": c.get("id", "version", fallback=None),
           "install.build": c.get("install", "build", fallback=None)}
    if manifest_raw is not None:
        got["app.manifest"] = json.loads(manifest_raw).get("info", {}).get("id", {}).get("version")
    elif ENV.get("REQUIRE_MANIFEST", "true") == "true":
        bad.append("no app.manifest")
    print(path, got, "want", want, "build", want_build)
    keep = ENV.get("BUILD_SCHEME", "derived") == "keep"
    for k, v in got.items():
        if k == "install.build":
            ok = bool(re.fullmatch(r"[1-9]\d*", v or "")) if keep else v == want_build
        else:
            ok = v == want
        if not ok:
            bad.append(f"{k}={v!r}")
    py = ENV.get("REQUIRE_PYTHON", "")
    if py:
        for name, raw in pyconfs.items():
            if raw is None:
                continue
            pc = parse(raw)
            for s in pc.sections():
                if "://" in s or (name == "restmap.conf" and pc.get(s, "handlertype", fallback="") != "python"):
                    continue
                if (pc.get(s, "python.required", fallback=None) != py
                        or pc.get(s, "python.version", fallback=None) != "python3"):
                    bad.append(f"{name} [{s}] lacks python.required = {py} / python.version = python3")
    if bad:
        sys.exit(f"package metadata is wrong for {want}:\n  " + "\n  ".join(bad))
    print("package metadata OK")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(*sys.argv[1:])
