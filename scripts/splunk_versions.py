#!/usr/bin/env python3
"""Read splunk-versions.json and resolve each tested version to a splunk/splunk image tag.

A version such as "10.4" maps to the floating Docker Hub tag of that name when Splunk
publishes one. Splunk does not publish every floating minor tag (there is no "10.6" tag,
only 10.6.2 / 10.6.2.5 / latest), so a missing one resolves to the newest tag of that
minor line, e.g. 10.6 -> 10.6.2.5. Never a pinned .0 unless that is all there is.
If Docker Hub cannot be reached, the file's fallback_images entry is used with a warning.

usage: splunk_versions.py <splunk-versions.json> [--offline-tags tags.json]
       splunk_versions.py <splunk-versions.json> --resolve <version> [--offline-tags tags.json]
       splunk_versions.py <splunk-versions.json> --splunkbase   (prints the list, for publish-splunkbase.yml)
Writes key=value lines to $GITHUB_OUTPUT (or stdout): matrix, floor, newest, splunkbase, images,
runners (or, with --resolve, image).
"""
import json, os, re, sys, urllib.request

HUB = "https://hub.docker.com/v2/repositories/splunk/splunk/tags?page_size=100&name="


def vtuple(tag):
    return tuple(int(p) for p in tag.split("."))


def hub_tags(prefix):
    url, names = HUB + prefix, []
    while url:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "splunk-versions"}), timeout=20) as r:
            d = json.load(r)
        names += [t["name"] for t in d.get("results", [])]
        url = d.get("next")
    return names


def resolve(version, tags):
    """Exact floating tag if published, else the newest <version>.N[.N] tag; None if no match."""
    line = re.compile(r"^" + re.escape(version) + r"(\.\d+)*$")
    cands = [t for t in tags if line.match(t)]
    if version in cands:
        return version
    return max(cands, key=vtuple) if cands else None


def load(path):
    cfg = json.load(open(path))
    test, sb, floor = cfg["test"], cfg["splunkbase"], cfg["floor"]
    errs = []
    if floor not in test:
        errs.append(f"floor {floor} is not in test {test}")
    if min(test, key=vtuple) != floor:
        errs.append(f"test {test} goes below the floor {floor}")
    if sb != sorted(sb, key=vtuple, reverse=True):
        errs.append(f"splunkbase {sb} is not newest first")
    if min(sb, key=vtuple) != floor:
        errs.append(f"splunkbase {sb} must end at the floor {floor}")
    if max(test, key=vtuple) != sb[0]:
        errs.append(f"newest tested {max(test, key=vtuple)} is not the newest Splunkbase version {sb[0]}")
    runners = cfg.get("runners", {})
    if runners and "default" not in runners:
        errs.append("runners needs a default")
    if any(k not in test and k != "default" for k in runners):
        errs.append(f"runners names versions that are not tested: {sorted(set(runners) - set(test) - {'default'})}")
    if errs:
        sys.exit("splunk-versions.json is inconsistent:\n  " + "\n  ".join(errs))
    return cfg


def runners_for(cfg):
    r = cfg.get("runners", {})
    default = r.get("default", "ubuntu-24.04")
    return {v: r.get(v, default) for v in cfg["test"]}


def opt(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def main(argv):
    cfg = load(argv[1])
    if "--splunkbase" in argv:
        print(",".join(cfg["splunkbase"]))
        return
    offline = opt(argv, "--offline-tags")
    one = opt(argv, "--resolve")
    images = {}
    for v in ([one] if one else cfg["test"]):
        try:
            tags = json.load(open(offline))[v] if offline else hub_tags(v)
            img = resolve(v, tags)
            if not img:
                sys.exit(f"no splunk/splunk tag matches {v}")
        except (OSError, ValueError, KeyError) as e:
            img = cfg.get("fallback_images", {}).get(v)
            if not img:
                sys.exit(f"cannot resolve Splunk {v} ({e}) and no fallback image is set")
            print(f"::warning::Docker Hub lookup for Splunk {v} failed ({e}); using fallback {img}", file=sys.stderr)
        images[v] = img
        print(f"Splunk {v} -> splunk/splunk:{img}", file=sys.stderr)
    out = {"image": images[one]} if one else {
        "matrix": json.dumps(cfg["test"], separators=(",", ":")),
        "floor": cfg["floor"],
        "newest": max(cfg["test"], key=vtuple),
        "splunkbase": ",".join(cfg["splunkbase"]),
        "images": json.dumps(images, sort_keys=True, separators=(",", ":")),
        "runners": json.dumps(runners_for(cfg), sort_keys=True, separators=(",", ":")),
    }
    dest = os.environ.get("GITHUB_OUTPUT")
    text = "".join(f"{k}={v}\n" for k, v in out.items())
    if dest:
        with open(dest, "a") as f:
            f.write(text)
    print(text, end="")


if __name__ == "__main__":
    main(sys.argv)
