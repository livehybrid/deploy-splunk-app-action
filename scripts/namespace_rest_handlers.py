#!/usr/bin/env python3
"""Give every [admin_external:*] REST handler file a name no other app can share.

splunkd finds `handlerfile = <name>.py` by its bare file name across the bin/ directories
of every installed app, and serves every stanza naming that file with the one copy it
picked. Two add-ons that both ship bin/ucc_settings_list_handler.py therefore answer each
other's settings endpoint with one app's code, lib/ and conf namespace: on 17 Dec 2026
TA-octopusenergy's GET .../ta_octopusenergy_settings/proxy was served by
TA-cloudflare-traffic-analytics' copy, read conf-ta_cloudflare_traffic_analytics_settings,
and returned 500 "Could not find object id=proxy". It does not depend on
handlerpersistentmode (false collides the same way) and is silent whenever the other
app's copy happens to answer 200.

UCC's own handlers are already namespaced (<restRoot>_rh_*.py). Custom handlers added by
the app (a shared helper, an account-info lookup) are not, so this runs after ucc-gen:

  namespace (default): rename bin/<name>.py to bin/<restRoot>_<name>.py and point the
             restmap stanzas at it. Refuses (exit 1) if another module in the app
             imports the handler by name, or the new name is taken.
  require:   fail on any handler file not starting with the app's restRoot or app id.
  off:       do nothing.

Usage: namespace_rest_handlers.py <output dir> --mode namespace|require|off
<output dir> holds one or more built apps (ucc-gen's output/); a single app dir also works.
"""
import argparse
import json
import pathlib
import re
import sys

STANZA = re.compile(r"^\s*\[(?P<name>[^\]]+)\]\s*$")
HANDLERFILE = re.compile(r"^(?P<lead>\s*handlerfile\s*=\s*)(?P<file>\S+?)(?P<trail>\s*)$")


def norm(s):
    return s.lower().replace("-", "_")


def rest_root(app):
    gc = app / "appserver" / "static" / "js" / "build" / "globalConfig.json"
    if gc.exists():
        try:
            root = json.loads(gc.read_text())["meta"]["restRoot"]
            if root:
                return root
        except (ValueError, KeyError, TypeError):
            pass
    return app.name


def handler_files(text):
    """{handler file: [stanza, ...]} for every [admin_external:*] stanza."""
    found, stanza = {}, None
    for line in text.splitlines():
        m = STANZA.match(line)
        if m:
            stanza = m.group("name")
            continue
        h = HANDLERFILE.match(line)
        if h and stanza and stanza.startswith("admin_external:"):
            found.setdefault(h.group("file"), []).append(stanza)
    return found


def namespaced(name, app, root):
    return norm(name).startswith((norm(root), norm(app.name)))


def importers(app, module):
    pat = re.compile(rf"^\s*(import|from)\s+{re.escape(module)}\b", re.M)
    return [str(p.relative_to(app)) for p in sorted((app / "bin").rglob("*.py"))
            if pat.search(p.read_text(errors="replace"))]


def rewrite(text, old, new):
    out, stanza = [], None
    for line in text.splitlines(True):
        m = STANZA.match(line.rstrip("\n"))
        if m:
            stanza = m.group("name")
        h = HANDLERFILE.match(line.rstrip("\n"))
        if h and stanza and stanza.startswith("admin_external:") and h.group("file") == old:
            nl = "\n" if line.endswith("\n") else ""
            line = f"{h.group('lead')}{new}{h.group('trail')}{nl}"
        out.append(line)
    return "".join(out)


def apps_under(root):
    root = pathlib.Path(root)
    if (root / "default").is_dir():
        return [root]
    return sorted(p for p in root.iterdir() if (p / "default").is_dir())


def process(app, mode):
    """Return a list of problems (empty when the app is fine or was fixed)."""
    restmap = app / "default" / "restmap.conf"
    if not restmap.exists():
        return []
    root = rest_root(app)
    text = restmap.read_text()
    problems = []
    for name, stanzas in handler_files(text).items():
        if namespaced(name, app, root):
            continue
        where = f"{app.name}: handlerfile {name} ({', '.join(stanzas)})"
        if mode == "require":
            problems.append(f"{where} is not namespaced: name it {root}_{name}")
            continue
        new = f"{root}_{name}"
        src, dst = app / "bin" / name, app / "bin" / new
        users = importers(app, pathlib.Path(name).stem)
        if not src.exists():
            problems.append(f"{where}: bin/{name} is missing")
        elif dst.exists():
            problems.append(f"{where}: bin/{new} already exists")
        elif users:
            problems.append(f"{where}: imported by {', '.join(users)}, rename it in the source")
        else:
            src.rename(dst)
            text = rewrite(text, name, new)
            print(f"{where} -> {new}")
    restmap.write_text(text)
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--mode", required=True, choices=["namespace", "require", "off"])
    a = ap.parse_args(argv)
    if a.mode == "off":
        print("rest-handler-names: off")
        return 0
    problems = []
    for app in apps_under(a.root):
        problems += process(app, a.mode)
    for p in problems:
        print(f"::error::{p}")
    if not problems:
        print("rest-handler-names: every admin_external handler file is namespaced")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
