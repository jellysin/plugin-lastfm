# Release 0.6.1

Release [v0.6.1](https://github.com/jellysin/plugin-lastfm/releases/tag/v0.6.1) was
published on 2026-12-26 at 17:49:03 UTC by run
[51982800726](https://github.com/jellysin/plugin-lastfm/actions/runs/51982800726) of
`release.yml`, dispatched by hand on the tag ref `refs/tags/v0.6.1`. The tag names
`f89d92d1524b41aaaa5d181104e1eb209ceec14d` (`chore(main): release 0.6.1 (#350)`), the
merged release commit on `main`. The values below were read back after publication.

This version needs Jellyfin 12.4 or newer.

## Why there is no release 0.6.0

Tag `v0.6.0` has an unpublished draft and no catalog entry. Its
[release run](https://github.com/jellysin/plugin-lastfm/actions/runs/50116254697)
passed the checks and the build and failed at the publish step with "Missing signature
bundle: checksums.txt.sigstore.json". The signed files expired after one day. A
[second run](https://github.com/jellysin/plugin-lastfm/actions/runs/51971145893) on
2026-12-26 stopped in the checks, because an exception recorded inside the tag had
expired on 2026-12-22.

The maintainer decided on 2026-12-26 to publish 0.6.1 instead. It contains every 0.6.0
change (`git merge-base --is-ancestor v0.6.0 v0.6.1` exits 0). The tag stays, because the
changelog compares 0.6.1 against it.

## Before the run

- CI, CodeQL and REUSE had succeeded on `f89d92d`.
- The signing rehearsal passed on the same commit
  ([run 51982274193](https://github.com/jellysin/plugin-lastfm/actions/runs/51982274193)).
- `prepare-release.yml` run
  [51982492432](https://github.com/jellysin/plugin-lastfm/actions/runs/51982492432)
  created the tag and one unpublished draft.
- The Jellyfin 12.4 requirement and the note about 0.6.0 were added to the draft text by
  hand. The changelog in `release.json`, which the Jellyfin catalog shows, does not
  contain them.

## Published release

`gh release view v0.6.1 -R jellysin/plugin-lastfm --json isDraft,isImmutable,publishedAt,assets`
returned `isDraft: false`, `isImmutable: true`, `publishedAt: 2026-12-26T17:49:03Z` and eight
assets, four artifacts and a signature bundle for each:

| Asset | SHA-256 |
| :--- | :--- |
| `plugin-lastfm-0.6.1.zip` | `a2917b063165b7e58eff460657314f02a27c2e4afba17453337e7cf4c0daf10a` |
| `release.json` | `9f90a87e89845a9efa0bf4ea7c65345228f75847a430763d015e98a653300fe4` |
| `sbom.spdx.json` | `c07fb1fea34557085935942c5346cf4ede184c64024e545f7066d3bfa6ee637f` |
| `checksums.txt` | `7f55711a8ed312c5a7d142c9c6613514cc7dadac0ba556131598776e181f7402` |
| `plugin-lastfm-0.6.1.zip.sigstore.json` | `fe93cafcb5ef88f60ac2e89ccac27d95e782c97516685da225fc8f8c1a9547bd` |
| `release.json.sigstore.json` | `908bce532f21133c489c818cb62be18de2ccc0f5a7b0045063c220bf7f1961cd` |
| `sbom.spdx.json.sigstore.json` | `f66a2abe410b189aa37b0cd78f8684d09913d50027bc9eec8bdd1cf06b9e5ae2` |
| `checksums.txt.sigstore.json` | `d4bc23f4ef11fd472c35019fb88717a4c7dea470a7f46a103dce710fc6d5242c` |

The ZIP is 788688 bytes. Its MD5 is `b09797180b765cc14fb2f9838875dd7f`, the value
`release.json` names. `sha256sum -c checksums.txt` passed on the downloaded files.

## Attestations and signatures

Both checks passed for each of the four downloaded artifacts:

```sh
gh attestation verify <asset> --repo jellysin/plugin-lastfm \
  --signer-workflow jellysin/plugin-lastfm/.github/workflows/build-signed.yml \
  --source-ref refs/tags/v0.6.1 \
  --source-digest f89d92d1524b41aaaa5d181104e1eb209ceec14d

cosign verify-blob <asset> --bundle <asset>.sigstore.json \
  --certificate-identity https://github.com/jellysin/plugin-lastfm/.github/workflows/build-signed.yml@refs/tags/v0.6.1 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

The attestation check with `release.yml` as the signer workflow refused the ZIP.

## Catalog entry

The Plugin Repository's update workflow opened
[jellysin/repo#111](https://github.com/jellysin/repo/pull/111). Its required checks
passed, and it merged on 2026-12-26 at 18:44:46 UTC as `50e8886`. Read back at 18:47 UTC,
`https://raw.githubusercontent.com/jellysin/repo/main/manifest.json` listed 0.6.1.0 with
`targetAbi` 12.4.0.0 and the MD5 above, next to 0.5.0.0, 0.4.0.0, 0.2.0.0 and 0.1.0.0.

## Catalog install

On 2026-12-27 at 14:24 UTC a fresh Jellyfin 12.4.0 server (image digest
`sha256:fea863d0cd9ec445985d9c75fc6ed64e38a1d2766cf0c250a33d553f4fc1b771`) installed
0.6.1.0 from `https://raw.githubusercontent.com/jellysin/repo/main/manifest.json`.
`tests/integration/catalog_install.py` made the check. To repeat it, run this from the
repository root:

```sh
python3 tests/integration/catalog_install.py --version 0.6.1.0 \
  --image jellyfin/jellyfin:12.4@sha256:fea863d0cd9ec445985d9c75fc6ed64e38a1d2766cf0c250a33d553f4fc1b771 \
  --report build/catalog-install-0.6.1.json
```

- Before the install the server listed no JellySin plugin.
- After the install it listed `JellySin Last.fm` 0.6.1.0 with status `Restart`.
- After each of two restarts it listed only that version, as `Active`.
- The installed `JellySin.Plugin.Lastfm.dll` has SHA-256
  `2ecc72b1f563366663a899aaf81079989a4eba4829a60dd2dc6de591de0ab977`, the digest of the
  same file inside the published `plugin-lastfm-0.6.1.zip`.

The check also refuses when it should: a second run with `--plant none-installed`, which
judges the empty listing from before the install, failed and named that listing. Neither
run connected a Last.fm account or played music.

## Release workflows afterwards

`release.yml` was turned on to start this run and turned off again right after the
dispatch. It has no push or pull request trigger.
