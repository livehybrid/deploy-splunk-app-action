"""Ask each fixture app's whoami endpoint which app's handler file answered.

usage: whoami.py [--expect own|collision]
own:       every app must be answered by its own copy (passes only with distinct handler files).
collision: at least one app must be answered by another app's copy (proves the fixture collides).
The answer comes from the path of the handler file that ran, not from restmap.conf.
"""
import base64
import json
import ssl
import sys
import time
import urllib.error
import urllib.request

APPS = {"TA-selftest-alpha": "ta_selftest_alpha_whoami", "TA-selftest-beta": "ta_selftest_beta_whoami"}
AUTH = "Basic " + base64.b64encode(b"admin:Changeme1!").decode()


def served_by(app, endpoint):
    url = f"https://127.0.0.1:8089/servicesNS/nobody/{app}/{endpoint}?output_mode=json"
    req = urllib.request.Request(url, headers={"Authorization": AUTH})
    last = "no answer"
    for _ in range(12):
        try:
            with urllib.request.urlopen(req, context=ssl._create_unverified_context(), timeout=60) as r:
                entry = {e["name"]: e["content"] for e in json.load(r)["entry"]}
                return entry["served_by"]["app"]
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read()[:300]!r}"
        except (OSError, ValueError, KeyError) as e:
            last = repr(e)
        time.sleep(5)
    sys.exit(f"{app}/{endpoint}: {last}")


expect = sys.argv[sys.argv.index("--expect") + 1] if "--expect" in sys.argv else "own"
got = {app: served_by(app, ep) for app, ep in APPS.items()}
for app, by in got.items():
    print(f"{app}: served by {by}")
wrong = [a for a, by in got.items() if by != a]
if expect == "own" and wrong:
    print(f"::error::answered by another app's handler file: {', '.join(wrong)}")
    sys.exit(1)
if expect == "collision" and not wrong:
    print("::error::no collision: the fixture no longer reproduces the shared handler file")
    sys.exit(1)
