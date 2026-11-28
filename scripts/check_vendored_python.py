#!/usr/bin/env python3
"""Fail if a built Splunk app vendors libraries the runtime Python cannot use.

Every supported Splunk (10.4+) runs add-ons on Python 3.13 (python.required = 3.13).
ucc-gen vendors whatever pip resolved for the interpreter that ran the build, so an
add-on built on 3.9 ships 3.9 wheels: grpcio (via solnlib's OpenTelemetry exporter)
arrives as grpc/_cython/cygrpc.cpython-39-x86_64-linux-gnu.so, which 3.13 cannot load.

Two checks over every *.dist-info and compiled extension under the app (lib/ and
lib/3rdparty/... alike):
  1. Requires-Python of each vendored distribution admits the runtime.
  2. Each compiled extension is built for the runtime: a version-specific tag
     (cpython-39-..., WHEEL Tag cp39-cp39-...) must name the runtime. abi3 and
     pure-Python wheels are fine.

It also prints the vendored distributions (name version), so a build log shows exactly
which library versions went into the package.

Usage: check_vendored_python.py <built app dir> [--runtime 3.13] [--mode require|warn]
Apps that vendor nothing pass.
"""
import argparse
import email
import pathlib
import re
import sys

EXT_TAG = re.compile(r"\.cpython-(\d)(\d+)[a-z]*-[^/]*\.so$|\.cp(\d)(\d+)[a-z]*-[^/]*\.pyd$")
WHEEL_TAG = re.compile(r"^Tag:\s*(\S+)-(\S+)-(\S+)\s*$", re.M)


def _specifier_set():
    try:
        from packaging.specifiers import SpecifierSet
    except ImportError:  # every pip vendors packaging
        from pip._vendor.packaging.specifiers import SpecifierSet
    return SpecifierSet


def _specifier_admits(spec, runtime):
    return _specifier_set()(spec).contains(runtime, prereleases=True)


def _abi_ok(interp, abi, want):
    """A wheel tag's ABI is usable on CPython `want` (e.g. '313')."""
    for a in abi.split("."):
        if a in ("none", "abi3"):
            return True
        m = re.fullmatch(r"cp(\d+)[a-z]*", a)
        if m and m.group(1) == want:
            return True
    return False


def check(app_dir, runtime):
    root = pathlib.Path(app_dir)
    want = runtime.replace(".", "")
    problems, inventory = [], []
    for info in sorted(root.rglob("*.dist-info")):
        rel = info.relative_to(root)
        meta = info / "METADATA"
        if meta.exists():
            m = email.message_from_string(meta.read_text(errors="replace"))
            name, ver = m.get("Name", info.name), m.get("Version", "?")
            inventory.append(f"{name} {ver} ({rel.parent})")
            rp = m.get("Requires-Python")
            if rp and not _specifier_admits(rp, runtime):
                problems.append(f"{name} {ver} in {rel.parent}: Requires-Python {rp} excludes Python {runtime}")
        wheel = info / "WHEEL"
        if wheel.exists():
            for interp, abi, plat in WHEEL_TAG.findall(wheel.read_text(errors="replace")):
                if not _abi_ok(interp, abi, want):
                    problems.append(f"{info.name} in {rel.parent}: wheel tag {interp}-{abi}-{plat} is not for Python {runtime}")
    for ext in sorted(p for p in root.rglob("*") if p.is_file() and (p.suffix in (".so", ".pyd"))):
        m = EXT_TAG.search(ext.name)
        if m:
            major, minor = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            if major + minor != want:
                problems.append(f"{ext.relative_to(root)}: compiled for Python {major}.{minor}, runtime is {runtime}")
    return problems, inventory


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("app_dir")
    ap.add_argument("--runtime", default="3.13")
    ap.add_argument("--mode", choices=("require", "warn"), default="require")
    a = ap.parse_args(argv)
    if not pathlib.Path(a.app_dir).is_dir():
        sys.exit(f"{a.app_dir}: not a directory")
    problems, inventory = check(a.app_dir, a.runtime)
    print(f"{len(inventory)} vendored distribution(s), checked against Python {a.runtime}:")
    for line in inventory:
        print(f"  {line}")
    if not problems:
        print("vendored libraries match the runtime Python")
        return 0
    if a.mode == "warn":
        for p in problems:
            print(f"::warning::{p}")
        return 0
    print("vendored libraries that the runtime Python cannot use:\n  " + "\n  ".join(problems), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
