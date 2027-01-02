# Contributing

Use a feature branch from main and a Conventional Commit PR title. Squash merging
keeps reviewed changes attributable in release notes. Required checks use
`strict: false`; there is no branch-up-to-date requirement. This repository targets
Jellyfin 12 only, using the .NET SDK pinned in `global.json` and committed exact
NuGet locks.

Commit messages and pull request texts credit people and bots only. A co-author
trailer or a generated-with footer that names a model or coding tool is refused by
`python tools/attribution.py`, which CI runs over the whole history and over the
title and text of each pull request.

## Build and validate

Use the Node and Python versions pinned in `.node-version` and `.python-version` for
the web build and validation helpers. Web
JavaScript is generated into the plugin's embedded-resource directory and is not
committed. Build it before compiling .NET:

```sh
npm ci --ignore-scripts
npm run build
npm run check
npm test
npx --no-install playwright install chromium
npm run test:e2e
dotnet restore --locked-mode
dotnet format --verify-no-changes --no-restore
dotnet build -c Release --no-restore
dotnet run --project tools/JellySin.CodePolicy -c Release --no-build -- --self-test
dotnet run --project tools/JellySin.CodePolicy -c Release --no-build -- src
dotnet test tests/JellySin.Plugin.Lastfm.Tests/JellySin.Plugin.Lastfm.Tests.csproj -c Release --no-build --collect:"XPlat Code Coverage" --results-directory build/coverage
python tools/coverage.py build/coverage
python -m unittest discover -s tests/python
```

To build and check the documentation site locally, install the hash-pinned site
generator into `build/docs-venv`, run a strict MkDocs build, and run
`tools/site_check.py`:

```sh
python3 -m venv build/docs-venv
build/docs-venv/bin/pip install --require-hashes -r .config/docs/requirements.txt
build/docs-venv/bin/mkdocs build --strict
python3 tools/site_check.py --self-test
python3 tools/site_check.py build/site
```

CI also audits npm/NuGet dependencies, checks repository policy and Action pins,
runs actionlint and Gitleaks, packages the DLL, and exercises real Jellyfin 12
containers, the oldest supported (`12.4`) and the newest, through `tools/smoke.py`
(`--server floor` or `--server newest`, the newest started with a published
server address that the Last.fm sign-in must name as its return). On the newest server
`tests/integration/proxied_sign_in.py` starts the Last.fm sign-in in a browser
behind a proxy that ends TLS and compares the server log with the clicks; its
README section names what it needs to run locally. `tests/integration/page_check.py`
then opens the plugin's pages there with a Last.fm stand-in on the run's own Docker
network and plays, imports history and syncs favourites as a listener; a page or a
listener flow that fails its check fails the step. CodeQL scans source and
Actions separately.
The secret scan covers every fetched ref. An exception is one full fingerprint in
`.gitleaksignore` with a reason and an expiry date; from that date the finding fails
again. The shared workflow from plurano/horistes runs the scan and its self-test plants
keys and an expired exception first.
Pull requests fail on advisories in production dependencies only; that tree is empty
today. `.github/workflows/audit.yml` audits the whole lock every day, fails on a finding
and keeps one open issue for it. `tools/dependency_audit.py --self-test` plants a
vulnerable lock first. Renovate raises security fixes without the three-day wait.
The local gate's SDK images in `tools/sdk.sh` move in one pull request with
`global.json` and `.node-version`. Their registries give no release time, so the
images skip the wait and follow the version files, which still wait; the Python
tests fail when either rule is missing. `tools/sdk.sh` adds the shared frameworks
of the ASP.NET Core runtime image to the SDK image because the plugin, its tests
and the code policy run on the .NET release of `TargetFramework` (the Jellyfin 12
host runtime), which a newer SDK lacks. Renovate keeps that image on the target's
major; the Python tests fail when the image, its layer or that rule is missing.
`make verify-all` also runs `reuse lint` (REUSE 6, the release line of the required
REUSE lint check) through `tools/reuse-lint.sh`, which fails when reuse 6 is not
installed. Because `REUSE.toml` labels the whole tree, the same script then runs
`tools/licence_coverage.py`: a file of a new type or in a new place fails until it
is declared there, in another `REUSE.toml` table, or in its own SPDX header.
A file that names an MIT origin, such as an adapted skill under `.agents/skills`,
must also be labelled MIT by a `REUSE.toml` table or its own header. `LICENSES/MIT.txt`
holds the licence text; each skill keeps its upstream notice in its own `LICENSE` file.
Semgrep runs through `tools/semgrep_gate.py` in three places: the lefthook pre-commit
job (staged files), `make verify-all` and the CI scanners job (every tracked file with a
scanned suffix). All three use the release pinned in `.config/semgrep/requirements.txt`, the registry packs
CI used before and the local rules in `.config/semgrep/`, which repeat before CI the
classes Codacy reported, starting with ReDoS-prone regular expressions. It starts
Semgrep on Python 3.14 with `uvx`, or `pipx` 1.5.0 or newer when uv is missing, and
says which one ran. Files that
Semgrep parses only in part, such as C# primary constructors, are listed, not passed
silently. `--self-test` writes planted cases to a temporary directory and fails when a
rule misses one or reports an unmarked line. The gate also runs the Opengrep audit rule
for subprocess calls that Codacy applies. Suppress one of its findings with a reason
comment and `# nosemgrep: <rule id>` on the lines directly above the call. A finding in
a file Praetor renders goes in the gate's `EXCEPTIONS` table with an expiry date, MEL
category, entry date, reason and line numbers, and the gate fails once that date has
passed. Any other finding of that rule in the file is still reported, and the gate
checks the table on every run, the self-test included.
`.config/lefthook/scripts/common.py` needs no row in either gate: Praetor renders a
`noqa` for Ruff S603 and a `nosemgrep` for this rule on its one `subprocess.Popen` call.
The `.standards.yaml` of the Praetor repository holds the two expiry dates; no gate here
checks them.
The next line of that call carries a waiver this repository adds itself, for Bandit B603
and the Semgrep rule `dangerous-subprocess-use-tainted-env-args`. Codacy reports both and
the local gates report neither. Praetor does not render this waiver yet, so re-adopting it
drops the waiver; add it again until the rendered file includes it.
Ruff runs through `tools/ruff_gate.py` in the CI scanners job, with the release pinned in
`.config/ruff/requirements.txt`. `ruff.toml` lists the Ruff patterns Codacy enables plus
the five EXE shebang rules, and is the only place to change them; Codacy reported EXE001 on
a pull request although its pattern list shows the EXE rules disabled.
A Python file that starts with a shebang line is committed executable (mode 100755), and
an executable Python file starts with one, the Praetor-rendered hook scripts included.
Suppress a finding on its line with
`# noqa: <code> - <reason>`. A per-file exception in `ruff.toml` needs the line
`# expires YYYY-MM-DD (MEL <A-D>, entered YYYY-MM-DD): <reason>` directly above it, and
the gate fails once that date has passed.

Codacy runs SonarC# in configuration-file mode: it reads rules from the root
`SonarLint.xml` and runs every Sonar rule when that file is missing.
`python3 tools/sonarlint_gate.py --write` renders it from
`.config/codacy/sonar-csharp.json`, the snapshot of the SonarC# patterns Codacy enables
for this repository. Change the snapshot, never the XML. `--from-api` rebuilds the
snapshot from saved pages of the Codacy API v3 pattern listing; supply
`--read-date YYYY-MM-DD` and optionally `--output PATH`. The Makefile and CI scanners
gate fails when the XML differs from the snapshot, but cannot see a pattern change
made in the Codacy UI because that API needs a token. Refresh the snapshot after
such a change. `tools/JellySin.CodePolicy/SonarLint.xml` stays separate and only sets
the S3776 threshold for the C# source policy.

Report unavailable checks and remaining limitations rather than claiming they ran.

Tests should cover observed behavior, cancellation, isolation, absent metadata,
HTTP failures, restart recovery and user-confirmed mutations. Coverage gates are
70% overall and 85% for security-sensitive code. Performance changes need a
repeatable workload and measurements; see benchmarks/README.md.
The C# source policy enforces 120 function lines, 60 AST statements and cognitive
complexity 30 using Roslyn and the official Sonar S3776 analyzer; its self-test
checks the gate itself. CI retains the production callback benchmark's JSON output.
Every compile also writes its compiler and analyzer diagnostics as SARIF 2.1 to
`build/sarif/<project>.sarif`, so a failed build can be read without the console log.
The coverage gate selects one newest Cobertura run and deduplicates physical source
lines across nested/generated classes. It measures the production assembly only,
requires 70% overall and 85% combined API/configuration/transport line coverage,
and never merges old runs or trusts summary percentages from the report header.

## Translations

Web UI text is translated via bundled JSON catalogs in `web/i18n/`.
English (`en.json`) is the source locale. To contribute a new translation:

1. Copy `web/i18n/en.json` to `web/i18n/<locale>.json` (for example, `fr.json` using the primary ISO 639-1 language code).
2. Translate each string, preserving all `{param}` placeholders without modifications.
3. Keep terminology consistent with Jellyfin's official translations for your language (for example, German uses natural, "Sie"-free imperative style).
4. Run the catalog and verification tests:
   ```sh
   npm run build
   npm test
   ```
   The test runner (`tests/web/i18n.test.mjs`) ensures every key and placeholder matches across catalogs and catches missing or unused keys.
5. Submit a pull request with your new locale file.

## Release and compatibility

Release-please collects commits in a release PR and updates `version.txt`, web
package versions and the changelog. It writes no tag and no release
(`skip-github-release: true`), whichever workflow runs it: the release tag and its one
unpublished draft come only from `prepare-release.yml` below. Two writers raced for
0.2.0 and left two drafts for one tag, which the release helper refuses to publish.
Release-please finds the previous release through its tag, which the prepare step
creates on the merged release commit. A merged release PR keeps the
`autorelease: pending` label until a workflow moves it once that tag exists, and
release-please opens no new release PR before then. Ordinary pushes and PR merges
never publish a release. `tests/python/test_release_please_config.py` holds the limits.

Release-please reads the Conventional Commit type, not its scope, so `fix(ci):`
still cuts a patch release. Use `ci:`, `build:`, `test:`, `docs:` or `chore:` when
no packaged plugin file changes. CI runs `tools/release_class.py` to refuse a
release-triggering pull request without a changed path in its `PRODUCT_PATHS`
list: `src/JellySin.Plugin.Lastfm/`, `web/`, `plugin.json`,
`runtime-dependencies.json`, `Directory.Build.props`, `tsconfig.json`,
`tools/bundle-catalogs.mjs` or `LICENSE`. Toolchain pins and lock files at the
root are not on it, so updating a build tool alone cuts no release. The check
also runs when the pull request title or text is edited. A non-empty
`BEGIN_COMMIT_OVERRIDE` block replaces the title and text for this check. A
`Release-As` footer passes with a warning only when the title and description
hold no releasing line. With one, the check refuses the pull request because it
would add a changelog entry for something that did not ship. Use `chore:` for
the title then. Nested commit blocks are judged too.

The first release was `0.1.0`, and the feature list in #96 targets `0.2.0`. With
`bump-minor-pre-major`, features and breaking changes both raise the minor version
below 1.0, so a release PR targets `1.0.0` only through an explicit `Release-As` footer.

Stable `vX.Y.Z` tags map to `X.Y.Z.0` for the assembly and Plugin Repository;
the minimum Jellyfin ABI is separately recorded in `plugin.json`.
Do not ship host-provided assemblies.

`targetAbi` in `plugin.json` is the floor: the oldest Jellyfin server the plugin
supports. Every `Jellyfin.*` package reference and `runtime-dependencies.json` stay
at exactly that version. Jellyfin stamps each release into the versions of its
assemblies, so a plugin compiled against a newer release is disabled as incompatible
by an older server, while a plugin compiled against the floor loads on the releases
above it. Two checks hold the references there, and Renovate does not propose these
packages:

- The release helper's package step, in CI and in the release workflow, refuses the
  plugin project's locked references and `runtime-dependencies.json` when they differ
  from the floor. `tools/floor_proof.py` plants a reference above and one below the
  floor in every CI run and fails unless the pinned helper packages the unchanged
  references and refuses both planted ones for the floor's sake.
- `python tools/abi_floor.py` and the Python tests fail on a differing reference in
  the test, benchmark and native probe projects.

Raising the floor changes `targetAbi`, the references and the lockfiles in one pull
request and ends support for the servers below it; the current floor is `12.4.0.0`,
so Jellyfin 12.0 to 12.3 servers are no longer supported.

`tools/smoke.py` is the only file that names the server images: `floor` is the
release in `targetAbi`, `newest` the latest Jellyfin 12. CI runs the load, isolation,
restart and native userdata checks on both, and each run fails unless the server
that answered reports the release its image tag names. Renovate moves the digest of
both and the release of `newest` only; `tools/abi_floor.py` also fails when the `floor`
image or its Renovate rule would leave the floor. Raising the floor changes both
with it.

An entry named after a release keeps that release because a check depends on what
changed in it. Renovate moves only its digest, and the Python tests fail when the
entry, its Renovate rule or the pattern Renovate reads the entries with would let it
run another release.

A maintainer separately decides when to publish. After reviewing and merging the
release PR, dispatch `prepare-release.yml` on `main` with the version tag and the full
SHA of the merged release commit. The release helper's prepare step checks that the
commit is on main and records the version in the tag, refuses a tag that names another
commit or a release that is already published, then creates the tag and one unpublished
draft whose text is the version's section of `CHANGELOG.md`. It creates only what is
missing, so a failed run is repeated with the same values. It publishes nothing, and a
tag created this way starts no workflow. The Python tests fail when the workflow gains
a trigger, a write permission beyond the one job's `contents`, a script or another step.

Then manually dispatch `release.yml` **on that tag ref**. This binds GitHub provenance
to the source tag. The publication workflow has no push or PR trigger and is never
dispatched by release-please. It reruns CI and builds production bytes. Packaging verifies the NuGet
production graph against the committed lock and restored assets, then creates a
deterministic ZIP, SPDX file/dependency inventory and checksums. The release metadata
carries the version's section of `CHANGELOG.md` as the text the Plugin Repository
shows; a tagged build without that section fails. Independent builds
in different checkout paths must produce the same four artifacts. The build runs in
the reusable `build-signed.yml`, which attests the artifacts and the SPDX SBOM and signs
each one with cosign keyless, so the signing identity is that file at the tag. A
separate publish job checks every artifact with `gh attestation verify` and
`cosign verify-blob` through `.github/actions/verify-signed`, the same check
`release-rehearsal.yml` runs on `main`. Only then does it verify existing draft bytes
and publish a complete release.
Immutable releases must be
enabled before publication. Retry by dispatching the same workflow on the same tag;
never use an upload replacement option or change already published bytes.

At publication, `dist/` contains the plugin ZIP, `release.json`, `checksums.txt`,
and `sbom.spdx.json`, each paired with a `.sigstore.json` bundle for eight files in total.
If the publish job fails, dispatch `recover-release.yml` on `main` with the original
tag and the ID of the failed Release run for that tag while its signed artifact is still available.
Recovery verifies and publishes the saved files without changing their bytes or the tag.
`build-signed.yml` keeps the signed artifact for one day, so start recovery within that day.
After it expires, recovery cannot run; fix the cause and release the next patch version instead.
Recovery shares the publication queue of the Release workflow for the same tag, so dispatch it only while no Release retry for that tag is waiting; otherwise the waiting retry is replaced.
A Release dispatch for the tag can likewise replace a waiting recovery; dispatch the recovery again while the signed artifact is still available.

The first release, `0.1.0`, was published this way on 2026-10-17; the record is
`docs/validation/release-0.1.0.md`. Each later release has its record next to it, such
as `docs/validation/release-0.2.0.md`.
Draft asset checks use authenticated numeric API identities; GitHub assigns their
canonical public download URLs when the release is published.

Production builds require the project-owned `LASTFM_API_KEY` and
`LASTFM_SHARED_SECRET` repository secrets. CI and fork PR builds do not receive them.
Release publication fails if they are absent or malformed. They become assembly
metadata in distributed plugin bytes and are extractable by server owners; build
secret storage does not turn a distributed desktop application secret into a
confidential server credential.

`canary.yml` builds main with the same application for a trial on one server before a
release exists. A maintainer dispatches it by hand; it refuses every ref but main,
creates no tag, draft or catalog entry and keeps its artefact for one day. The build is
versioned `0.0.<run>`, below every release, and its archive is named
`plugin-lastfm-canary-*`, so it cannot pass as a release. The artefact carries the
application as a release does. `tools/canary.py` refuses a build without the application
or under another version, and the Python tests fail when the workflow gains a trigger,
a write permission, a longer retention or a script that names the application.
A plugin copied in by hand is listed in no Plugin Repository, so Jellyfin's page for it
shows "An error occurred while getting the plugin details from the repository." This is
expected for a canary and says nothing about the plugin itself.

Only the built-in repository token is used. Bot PR CI is explicitly dispatched;
publication requires the separate maintainer action described above.
GitHub may additionally require a maintainer to approve the actual bot-created
PR workflow run. Review and approve it through GitHub; a dispatched run alone may
not satisfy that pending PR check. Required checks remain enforced.
The [Plugin Repository](https://github.com/jellysin/repo) has separate ownership,
so this repository needs no cross-repository write token. All shared tooling is
pinned to full SHAs in [release-helper](https://github.com/jellysin/release-helper).
The Python tests fail unless every workflow reference to it names the same commit and
the release that commit is. Renovate moves the `uses:` lines and the two checkout refs
of the independent rebuilds in one pull request, and the tests fail when its entry
for the checkouts no longer reads each ref.

The engineering baseline is in
[JellySin principles](https://github.com/jellysin/.github/blob/main/docs/principles.md).
Keep third-party notices and Last.fm data rights separate from this code's EUPL-1.2.
