# Splunk App CI/CD

Reusable GitHub Actions building blocks for packaging, vetting and publishing
Splunk apps and add-ons. One place to change a gate, every add-on gets it.

This repo gives you:

1. **A composite action** (`action.yml`) that builds and packages a UCC add-on.
2. **Reusable workflows** (`.github/workflows/`) for AppInspect and publishing
   (GitHub release and Splunkbase).
3. **The supported Splunk versions** (`splunk-versions.json`), the one place the
   CI matrix and the Splunkbase compatibility list come from.
4. **Building-block actions** for repos that write their own build: versioning
   and packaging, the Splunk-in-Docker test harness and Playwright browser tests
   (see [Building blocks](#building-blocks)).

Most repos use the reusable workflows, and either the composite action or their
own build step. A complete worked example lives in
[`livehybrid/splunk-app-cicd-pattern`](https://github.com/livehybrid/splunk-app-cicd-pattern).

## The pattern

```
  Commit / PR  ->  ucc-gen build  ->  AppInspect  ->  package  ->  publish
                                     cloud+future     + commit     release /
                                                        hash       Splunkbase
```

## Composite action

Builds a UCC add-on with `ucc-gen`, packages it as a tarball versioned
`<tag>+<short commit hash>`, and uploads it as an artifact named `dist`.

| Input | Description | Required | Default |
|-------|-------------|----------|---------|
| `python-version` | Python that runs `ucc-gen`; pip vendors libraries for this interpreter, so match the runtime. | No | `3.13` |
| `runtime-python` | Python the add-on runs on in Splunk (`python.required`). | No | `3.13` |
| `check-vendored-python` | `require`, `warn` or `off`: vendored libraries must admit `runtime-python` (Requires-Python) and carry no compiled extension for another Python. | No | `require` |
| `rest-handler-names` | `namespace`, `require` or `off`: every `[admin_external:*]` handler file must start with the app's restRoot. `namespace` renames the others to `<restRoot>_<name>`; `require` fails instead. | No | `namespace` |

Every supported Splunk (10.4+) runs add-ons on Python 3.13. An add-on built on 3.9
ships 3.9 wheels: grpcio (pulled in by solnlib's OpenTelemetry exporter) arrives as
`grpc/_cython/cygrpc.cpython-39-x86_64-linux-gnu.so`, which 3.13 cannot load. The
vendored-libraries check also prints every vendored distribution and version.

splunkd finds a REST handler's `handlerfile` by its bare file name across the `bin/`
of every installed app, and serves every stanza naming that file with the one copy it
picked. Two add-ons that both ship `bin/ucc_settings_list_handler.py` answer each
other's settings endpoint with one app's code and conf namespace (TA-octopusenergy's
proxy settings returned 500 "Could not find object id=proxy" once
TA-cloudflare-traffic-analytics was installed, 17 Dec 2026), whatever
`handlerpersistentmode` says. UCC's generated handlers are already
`<restRoot>_rh_*.py`; `rest-handler-names` gives the app's own handlers the same
prefix after `ucc-gen`. A handler another module imports by name is refused rather
than renamed.

It uploads the artifact `dist` for later jobs to consume. It declares no
outputs, and it does **not** run AppInspect: that is the `appinspect-cli`
workflow below.

```yaml
jobs:
  package:
    runs-on: ubuntu-latest
    steps:
      - uses: livehybrid/deploy-splunk-app-action@v1
        with:
```

If you need control over the build (a different app directory, permission
normalisation, a custom tarball name), write the build steps in your own repo
and keep using the reusable workflows below. That is what most add-ons in the
estate do, and the example repo shows it.

## Reusable workflows

All of them expect the packaged tarball in an artifact named `dist`, so run
them `needs:` your build job.

### `appinspect-cli.yml`

AppInspect CLI, one job per tag, `fail-fast: false` so you see every tag's
result in one run. No Splunkbase account needed.

| | |
|---|---|
| Inputs | `tags` (required, string) comma separated, e.g. `cloud,future,private_victoria` |
| Secrets | `token` (required) usually `${{ secrets.GITHUB_TOKEN }}`, used to post the results markdown |

`cloud` answers "will this run on Splunk Cloud?". `future` answers "what is
about to break?", which is the tag most people miss. Findings can be waived in
a committed `.appinspect.expect.yaml`.

### `appinspect-api.yml`

The same vetting Splunkbase runs, via the AppInspect API. Runs
`included_tags: private_victoria`, `excluded_tags: offensive`, and uploads
`AppInspect_response.html` as an artifact. Skipped for `dependabot[bot]`, which
gets no secrets.

| | |
|---|---|
| Inputs | none |
| Secrets | `splunkbase_username`, `splunkbase_password` (both required) |

Needs a Splunkbase account, so gate the job if you want forks to stay green.
API-side findings are waived in a committed `.appinspect_api.expect.yaml`.

### `publish.yml`

Creates or updates a GitHub release and attaches every `*.tar.gz` it finds.
Conditioned on `startsWith(github.ref, 'refs/tags/v')`, so a stray commit
cannot ship an add-on.

| | |
|---|---|
| Inputs | none |
| Secrets | none |

### `publish-splunkbase.yml`

Publishes the packaged artifact to the app's existing Splunkbase listing
through the Splunkbase release API. Same flow Splunk use for their own add-ons:

1. Checks the public listing before sending anything: the package's app id
   must match the listing, the listing must not be archived, and the version
   must be newer than the newest release. A version that is already published
   counts as success, so re-running a tag pipeline is a no-op.
2. Logs in at `api.splunk.com` for a JWT (Splunkbase's preferred auth).
3. Uploads the release **hidden**.
4. Waits for Splunkbase's own validation.
5. Only on a pass: makes the release public with release notes, and sets it as
   the listing's latest release.

A failed validation never goes public; it leaves a hidden release you can
delete in the Splunkbase UI. A public release can never be deleted or
replaced, which is why it is the last step.

Runs on a `v*` tag, or for an existing GitHub release via `release_tag`.
Tag-triggered uploads are **off** until the caller repo sets the repository
variable `SPLUNKBASE_PUBLISH_ENABLED=true`, so a fork or a fresh template
never uploads by accident. `dry_run` and `force` run regardless.

| | |
|---|---|
| Inputs | `app_id` (required), `splunk_versions` (default: the `splunkbase` list in `splunk-versions.json` at `tooling_ref`), `cim_versions`, `visible` (default `true`), `release_notes` (default links the GitHub release), `release_tag`, `dry_run`, `force`, `package_id` (finish an upload that timed out), `timeout_seconds` (default 1800), `tooling_ref` (default `v1`) |
| Secrets | `splunkbase_username`, `splunkbase_password` (the same splunk.com account as the AppInspect API) |

Leave `splunk_versions` unset: the default comes from the same file that drives
the CI matrix, so the listing claims exactly the range that was tested. Pass it
only for an app whose range differs from the estate's. The first release of a brand-new app has to be created in
the Splunkbase UI, because the API can only add releases to a listing.

The publisher is `splunkbase-publish/publish.py`, standard library only, so it
also runs by hand:

```bash
SPLUNKBASE_USERNAME=... SPLUNKBASE_PASSWORD=... python3 splunkbase-publish/publish.py \
  --app-id 4207 --package dist/ --splunk-versions 10.6,10.4,10.2,10.0,9.4 --dry-run
```

### `deploy-scde.yml`

Optional, off by default, and not part of the recommended pattern. Installs the
packaged artifact onto a Splunk Cloud Developer Edition stack via ACS, with
credentials pulled from 1Password at runtime. It runs only when the caller sets
the repository variable `SCDE_DEPLOY_ENABLED=true` or passes `force: true`.
Inputs: `force`, `artifact`, `vault`, `stack_item`. Secret:
`op_service_account_token`.

## Building blocks

All referenced at the same tag as everything else, e.g.
`livehybrid/deploy-splunk-app-action/splunk-docker/start@v1`. Each is proven by
`.github/workflows/actions-selftest.yml` against real Splunk on every tested
version, with a negative case per guard.

### Splunk versions: `splunk-versions`

Reads `splunk-versions.json`: floor 10.4, CI tests `10.4` and `10.6`, Splunkbase
lists `10.6,10.5,10.4` (policy of 28 Nov 2026). Changing the floor is one edit to
that file and a release. A version resolves to the floating Docker Hub tag of the
same name or, when Splunk publishes none (there is no `10.6` tag), to the newest
image of that minor line (10.6 -> 10.6.2.5), never a pinned .0. If Docker Hub
cannot be reached, `fallback_images` in the file is used, with a warning.

| Output | Example |
|---|---|
| `matrix` | `["10.4","10.6"]`, for `fromJSON()` |
| `floor`, `newest` | `10.4`, `10.6` |
| `splunkbase` | `10.6,10.5,10.4` |
| `images` | `{"10.4":"10.4","10.6":"10.6.2.5"}` |
| `runners` | `{"10.4":"ubuntu-22.04","10.6":"ubuntu-24.04"}`: the runner each version's Splunk Docker jobs need |

Splunk 10.4's MongoDB KV store refuses Linux 6.19 and newer (SERVER-121912), and
GitHub's ubuntu-24.04 and 26.04 runners run 7.0 (28 Nov 2026), so a 10.4 leg there
has no KV store. Jobs on GitHub-hosted runners take
`runs-on: ${{ fromJSON(needs.splunk-versions.outputs.runners)[matrix.splunk] }}`;
repos on their own runners (`vars.CI_RUNS_ON`) keep their own `runs-on`. `start`
waits for the KV store and warns when it is not ready (`kvstore: require` fails
instead, for apps that use it).

```yaml
jobs:
  splunk-versions:
    runs-on: ubuntu-latest
    outputs:
      matrix: ${{ steps.v.outputs.matrix }}
    steps:
      - id: v
        uses: livehybrid/deploy-splunk-app-action/splunk-versions@v1
  integration-test:
    needs: [package, splunk-versions]
    strategy:
      matrix:
        splunk: ${{ fromJSON(needs.splunk-versions.outputs.matrix) }}
```

### Versioning and packaging: `app-version`, `app-package`

`app-version` (before your build) outputs `TAG_VERSION`, `VERSION_WITH_HASH`
(`<tag>+<sha7>`, or `<branch-version>+<sha7>` off a tag; `branch-version`
defaults to `describe`, the latest `v*` tag via `git describe`, or
`0.0.0-g<sha7>` with no tag; pass a fixed version such as `1.0.0` to pin it)
and `BUILD` (MAJ*10000+MIN*100+PATCH). Your own
build step stays in your repo. `app-package` (after it) stamps `[launcher]` and
`[id]` version, `[install] build` and `app.manifest`, normalises permissions,
writes `dist/<app>-<version>.tar.gz` and verifies the tarball against a version
it recomputes from the ref and git itself. Inputs: `app-dir` (required),
`app-id`, `stamp`, `normalise-permissions`, `require-manifest`,
`rest-handler-names` (`namespace`, `require` or `off`, default `namespace`, as for
the composite action: runs before the tarball is made), `branch-version` (as
for `app-version`; give both the same value),
`require-python` (e.g. `3.13`: every input and Python REST handler, persistent
`[script:...]` stanzas included, must carry `python.required`/`python.version`), `runtime-python` and `check-vendored-python`
(as for the composite action), `dist`.

**Changed:** `app-package` now renames REST handler files to `<restRoot>_<name>`
like the composite action does (set `rest-handler-names: off` to opt out), and
`branch-version` defaults to `describe` in both sub-actions, so untagged builds
read `<last tag>+<sha7>` instead of `1.0.0+<sha7>`. Callers that want
the old stamp pass `branch-version: "1.0.0"` to both actions.

### Splunk in Docker: `splunk-docker/*`

| Action | Does |
|---|---|
| `free-disk` | Deletes .NET, Android SDK, GHC and CodeQL (13 -> 31 GB free); Splunk refuses searches under 5 GB |
| `start` | Resolves `version` to an image, optionally `chmod -R` the staged `app-dir`, then `docker compose up --wait`, so Splunk and every mock or proxy with a healthcheck is healthy. Compose variables pass through the step's `env`; also `compose-args`, `working-directory`, `wait-timeout`, `quiet` |
| `expected-python` | Fails unless splunkd launched the app's inputs and every launch used `python` (default 3.13), read from splunkd's own ExecProcessor log; `script` narrows it to one input |
| `logs` | With `if: failure()`: compose logs for `services`, and `files` inside `container` |
| `teardown` | With `if: always()`: `docker compose down -v` |

Your repo keeps its own compose file (mocks, proxies, ports) under `docker/`.

### Browser tests: `playwright`

Node, `npm ci`, Chromium, `npx playwright test`, then uploads `results-path` as
`artifact-name` whatever the result. `ucc-helpers: ucc/ucc-helpers.js` installs
the shared UCC page helpers (`playwright/ucc-helpers.js`) there first; repos do
not commit their own copy, so every add-on runs the same, latest one. Splunk
URLs and credentials come from the step's `env`.

## End to end

```yaml
name: Splunk App CI/CD

on:
  push:
    branches: ["**"]
    tags: ["v*.*.*"]
  pull_request:

permissions:
  pull-requests: write
  actions: write
  checks: write
  contents: write

jobs:
  package:
    runs-on: ubuntu-latest
    steps:
      - uses: livehybrid/deploy-splunk-app-action@v1
        with:
          python-version: "3.11"

  appinspect:
    needs: package
    uses: livehybrid/deploy-splunk-app-action/.github/workflows/appinspect-cli.yml@v1
    with:
      tags: "cloud,future,private_victoria"
    secrets:
      token: "${{ secrets.GITHUB_TOKEN }}"

  appinspect-api:
    needs: appinspect
    # Opt in: set the repo variable APPINSPECT_API=true and add the secrets.
    if: vars.APPINSPECT_API == 'true'
    uses: livehybrid/deploy-splunk-app-action/.github/workflows/appinspect-api.yml@v1
    secrets:
      splunkbase_username: ${{ secrets.SPLUNKBASE_USERNAME }}
      splunkbase_password: ${{ secrets.SPLUNKBASE_PASSWORD }}

  publish:
    needs: appinspect
    permissions:
      contents: write
    uses: livehybrid/deploy-splunk-app-action/.github/workflows/publish.yml@v1

  publish-splunkbase:
    # Tag runs only, after the GitHub release. Off until the repo variable
    # SPLUNKBASE_PUBLISH_ENABLED=true; app id from the repo variable too.
    needs: publish
    permissions:
      contents: read
    uses: livehybrid/deploy-splunk-app-action/.github/workflows/publish-splunkbase.yml@v1
    with:
      app_id: ${{ vars.SPLUNKBASE_APP_ID }}
    secrets:
      splunkbase_username: ${{ secrets.SPLUNKBASE_USERNAME }}
      splunkbase_password: ${{ secrets.SPLUNKBASE_PASSWORD }}
```

To publish a release that already exists on GitHub (or to rehearse with
`dry_run`), add a small dispatch workflow:

```yaml
name: Publish a release to Splunkbase
on:
  workflow_dispatch:
    inputs:
      tag: { description: "Existing release tag, e.g. v1.2.2", required: true }
      dry_run: { type: boolean, default: true }
jobs:
  publish:
    permissions:
      contents: read
    uses: livehybrid/deploy-splunk-app-action/.github/workflows/publish-splunkbase.yml@v1
    with:
      app_id: ${{ vars.SPLUNKBASE_APP_ID }}
      release_tag: ${{ inputs.tag }}
      dry_run: ${{ inputs.dry_run }}
      force: true
    secrets:
      splunkbase_username: ${{ secrets.SPLUNKBASE_USERNAME }}
      splunkbase_password: ${{ secrets.SPLUNKBASE_PASSWORD }}
```

## Run the same checks locally

```bash
pip install splunk-add-on-ucc-framework splunk-appinspect
ucc-gen build --source package --ta-version 1.0.0
splunk-appinspect inspect output/<your-app> --included-tags cloud,future
```

Same tags as CI, so a local pass means a CI pass.

## Versioning

Callers pin `@v1`, the moving major tag; every release is also tagged
`v1.MINOR.PATCH` (pin one for a frozen build). A change that could break a
caller is a new major. Reusable workflows, composite actions and building blocks
all take the same tag, and `publish-splunkbase.yml` fetches its tooling at
`tooling_ref` (default `v1`).
