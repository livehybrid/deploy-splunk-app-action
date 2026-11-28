#!/usr/bin/env python3
"""Stamp a built Splunk app with its version and build.

usage: stamp_app_version.py <app-dir> <version-with-hash> <build|keep>

Sets [launcher] version, [id] version and [install] build in default/app.conf (adding a
missing key or stanza, editing lines in place so comments and order survive) and
info.id.version in app.manifest when the app has one.
"""
import json
import pathlib
import re
import sys


def set_keys(text, wanted):
    """wanted: {stanza: {key: value}}. Returns the new text."""
    out, stanza, seen = [], None, {s: set() for s in wanted}

    def flush(st):
        for k, v in wanted.get(st, {}).items():
            if k not in seen[st]:
                i = len(out)
                while i > 0 and not out[i - 1].strip():
                    i -= 1
                out.insert(i, f"{k} = {v}")
                seen[st].add(k)

    for line in text.splitlines():
        m = re.match(r"^\s*\[([^\]]+)\]\s*$", line)
        if m:
            if stanza in wanted:
                flush(stanza)
            stanza = m.group(1).strip()
            out.append(line)
            continue
        km = re.match(r"^(\s*)([^=#;\s][^=]*?)\s*=", line)
        if stanza in wanted and km and km.group(2) in wanted[stanza]:
            k = km.group(2)
            out.append(f"{km.group(1)}{k} = {wanted[stanza][k]}")
            seen[stanza].add(k)
            continue
        out.append(line)
    if stanza in wanted:
        flush(stanza)
    for st, kv in wanted.items():
        missing = {k: v for k, v in kv.items() if k not in seen[st]}
        if missing:
            if out and out[-1].strip():
                out.append("")
            out.append(f"[{st}]")
            out += [f"{k} = {v}" for k, v in missing.items()]
    return "\n".join(out) + "\n"


def main(app_dir, version, build):
    app = pathlib.Path(app_dir)
    conf = app / "default" / "app.conf"
    if not conf.is_file():
        sys.exit(f"{conf} not found")
    if build != "keep" and not re.fullmatch(r"\d+", build):
        sys.exit(f"build {build!r} is not numeric")
    wanted = {"launcher": {"version": version}, "id": {"version": version}}
    if build != "keep":
        wanted["install"] = {"build": build}
    conf.write_text(set_keys(conf.read_text(), wanted))
    manifest = app / "app.manifest"
    if manifest.is_file():
        m = json.loads(manifest.read_text())
        m.setdefault("info", {}).setdefault("id", {})["version"] = version
        manifest.write_text(json.dumps(m, indent=4, ensure_ascii=False) + "\n")
    print(f"stamped {app.name}: version {version}, build {build}"
          + ("" if manifest.is_file() else " (no app.manifest)"))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
