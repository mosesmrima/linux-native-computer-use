# Publishing

There are two independent release channels:

- **npm** (`linux-native-computer-use`): the CLI, the agent commands, skills, project sources and the pinned agent-desktop x86_64 archive. It does not contain compositor packages or their sources.
- **GitHub Releases tagged `compositor-vN`**: the patched compositor packages, their corresponding sources, `SHA256SUMS` and a CycloneDX `bom.cdx.json`. The npm package pins every asset by SHA-256 in `integrations/release/compositor-manifest.json` (shipped as `kit/compositor-manifest.json`), and `linux-native-computer-use compositor` verifies each download against it.

## npm from main

Pushes to `main` run the release build and scan. A new stable version in `integrations/npm/package.json` publishes to npm as `latest` after the build passes. An existing version must have identical tarball bytes. The GitHub tag `vVERSION` identifies the release commit.

1. Set the new version in the npm manifest. Keep its repository URL and package name aligned with this repository and npm.
2. Run `python3 integrations/release/prepare-inputs.py`. It restores the digest-pinned agent-desktop archive from the public 0.1.0 baseline and runs `integrations/package-release`, which assembles the kit from the checkout and fails if `bom.cdx.json` differs from `integrations/release/sbom.py` output for the kit. To regenerate it, run `python3 integrations/release/sbom.py /path/to/extracted/kit > bom.cdx.json` (the extracted `dist/linux-native-computer-use-kit.tar.gz`).
3. Run `integrations/package-npm`. It refuses a payload containing compositor packages or sources and a tarball over 6 MB, and prints the size.
4. Commit the source, manifest and BOM together and push to `main`. Check the Actions run, the npm provenance, and the version resolved by `npm view linux-native-computer-use@latest version`.

The build verifies the Vercel hash and the compositor manifest, checks the inventory against the actual kit, scans Git history and the extracted npm payload with redacted output, and runs an offline installation in a clean prefix. The publish job uses a GitHub-hosted runner, the `npm-production` environment restricted to the `main` branch, and a short-lived OIDC credential. GitHub tags are written by a separate job. Maintainers can rerun the workflow from `main` after a transient failure. npm can take time to make a new version public.

## Compositor release assets

Build workflows and `integrations/package-compositor` produce packages; they never create releases. A maintainer publishes a verified asset set:

1. Add the builds to `integrations/release/compositor-manifest.json` with `"tag": "compositor-vN"`. Asset names must survive GitHub's renaming (only `A-Z a-z 0-9 . _ -`); keep the Debian/RPM name in `"file"` when it differs, because `.dsc` files refer to their companions by that name. The validator requires `"asset"` to be exactly GitHub's renaming of `"file"` (each character outside that set becomes `.`). `"requires"` versions are compared exactly with the installed ones: dpkg's `${Version}` for the host architecture on Debian/Ubuntu, `[EPOCH:]VERSION-RELEASE` (epoch only when set) from `rpm -q` on Fedora. New builds are `"experimental"`; only builds verified on a real login are `"qualified"`.
2. Restore the inputs. For `compositor-v1` that is `python3 integrations/release/prepare-inputs.py --compositor`, which copies the qualified packages to `dist/`, their Debian sources and the project source tarball to `build/release-inputs/`, and writes that tarball from the 0.1.0 baseline itself, so it always corresponds to the qualified packages; it only notes when the checkout's native sources have moved on (those changes need a new `compositor-vN` build).
3. Run `integrations/release/compositor-release --tag compositor-vN`. It verifies every file against the manifest, refuses a build without corresponding sources, writes `dist/compositor-vN/` (assets, `SHA256SUMS`, `bom.cdx.json`) and `dist/compositor-vN-notes.md`, and prints the `gh release create` command.
4. Run `integrations/release/scan dist/compositor-vN`, then the printed `gh release create` command. Binaries and their sources are always uploaded together in the same release.
5. Ship the manifest change in the next npm version. CI's `compositor-assets` job rebuilds `compositor-v1` from the baseline on every pull request. Before a new npm version is published, the publish workflow runs `integrations/release/check-compositor-assets`, which downloads every asset the manifest names from GitHub Releases and verifies its SHA-256; it refuses `compositor-vPENDING` tags, so publish the compositor release first.

The CycloneDX inventories cover direct shipped archives and the executables in the Vercel archive. Runtime dependencies and per-file upstream license details are described in the Debian package metadata. They do not enumerate every upstream source file or statically linked dependency.

GitHub secret scanning and push protection are enabled. The scanner configuration has two exceptions matching literal lines in the pinned upstream archives. The scan redacts any reported values. Treat a new credential finding as sensitive and revoke a genuine exposed credential with its issuer.
