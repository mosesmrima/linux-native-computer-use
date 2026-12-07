# Publishing from main

Pushes to `main` run the release build and scan. A new stable version in `integrations/npm/package.json` publishes to npm as `latest` after the build passes. An existing version must have identical tarball bytes. The GitHub tag `vVERSION` identifies the release commit.

1. Set the new version in the npm manifest. Keep its repository URL and package name aligned with this repository and npm.
2. Regenerate `bom.cdx.json` with `python3 integrations/release/sbom.py /path/to/extracted/kit > bom.cdx.json`. The kit is available inside the previously published npm package. For changes to native inputs, use the newly qualified kit.
3. Run `python3 integrations/release/prepare-inputs.py`, then `integrations/package-npm`. This copies current host code and integration sources from the checkout. The two Debian binaries, Debian source files, and Vercel archive come from the digest-pinned public baseline. Changes to native build inputs require rebuilt, qualified binaries and an updated baseline and manifests.
4. Commit the source, manifest and BOM together and push to `main`. Check the Actions run, the npm provenance, and the version resolved by `npm view linux-native-computer-use@latest version`.

The build verifies the Debian and Vercel hashes, checks the inventory against the actual kit, scans Git history and the extracted npm payload with redacted output, and runs an offline installation in a clean prefix. The publish job uses a GitHub-hosted runner, the `npm-production` environment restricted to the `main` branch, and a short-lived OIDC credential. GitHub tags are written by a separate job. Maintainers can rerun the workflow from `main` after a transient failure. npm can take time to make a new version public.

The CycloneDX inventory covers direct shipped archives and the executables in the Vercel archive. Runtime dependencies and per-file upstream license details are described in the Debian package metadata. The SBOM does not enumerate every upstream source file or statically linked dependency.

GitHub secret scanning and push protection are enabled. The scanner configuration has two exceptions matching literal lines in the pinned upstream archives. The scan redacts any reported values. Treat a new credential finding as sensitive and revoke a genuine exposed credential with its issuer.
