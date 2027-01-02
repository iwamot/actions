# actions

iwamot's shared GitHub Actions composite actions.

## Actions

| Action | Purpose |
|--------|---------|
| `cargo-publish` | Checkout caller repo, set the crate version from tag, and publish to crates.io via Trusted Publishing. |
| `docker-build-digest` | Build a Docker image for a single platform by digest and upload it as an artifact. |
| `docker-merge-and-sign` | Merge per-platform digests into a manifest list, push it with semver and latest tags, sign the image with cosign, attach an SBOM attestation, and upload a SLSA build provenance attestation. |
| `go-publish` | Checkout caller repo, setup mise, run `goreleaser release` for the pushed tag, and attest SLSA build provenance for every artifact listed in `dist/checksums.txt`. |
| `homebrew-tap-pr` | Open an auto-merging pull request on `iwamot/homebrew-tap` that updates the cask GoReleaser wrote under `dist/`. |
| `mise-validate` | Checkout caller repo, setup mise from `mise.toml`, cache Go, Rust and uv builds when the repository has them, and run `validate.sh`. |
| `npm-publish` | Checkout caller repo, install with `aube`, set version from tag, build, and publish to npm with provenance. |
| `release-tag` | Resolve a tag push or create a stable version tag at the default-branch commit for a manual release. |
| `release-draft` | Create a draft GitHub Release for the pushed tag with auto-generated notes; idempotent (recreates an existing draft for the tag). |
| `release-upload` | Attach local files to a GitHub Release, replacing assets with the same names. |
| `release-publish` | Publish (un-draft) the GitHub Release for the pushed tag. |
| `uv-publish` | Checkout caller repo, build with `uv`, generate PEP 740 publish attestations, and publish to PyPI via Trusted Publishing. |

## Usage

Each action is invoked from a workflow step via `uses:`.

### `cargo-publish`

Set the crate version from the pushed tag (`refs/tags/vX.Y.Z` → `X.Y.Z`) in `Cargo.toml` and the crate's own `Cargo.lock` entry, and run `cargo publish` with a short-lived token from crates.io Trusted Publishing (`rust-lang/crates-io-auth-action`). This action handles checkout internally, so the caller should not run `actions/checkout` before it.

Expects the caller's `mise.toml` to provide `rust`. The crate's own `version` line must be the first line of `Cargo.toml` that starts with `version =`. The caller must register the calling workflow as a Trusted Publisher on crates.io, which is possible only after the crate's first release has been published by hand, and grant `id-token: write` for OIDC. A `production` environment is recommended at the caller's job level.

```yaml
name: Publish

on:
  push:
    tags: ['v*.*.*']

permissions:
  contents: read

jobs:
  publish-crates:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    environment: production
    permissions:
      contents: read
      id-token: write
    steps:
      - uses: iwamot/actions/cargo-publish@<sha> # vX.X.X
```

### `docker-build-digest`

Per-platform leg of a multi-arch Docker build. Builds the image, pushes to the registry by digest (no tag), and uploads the digest as an artifact so a downstream job can merge platform digests into a manifest list.

The caller must log in to the target registry before invoking this action. This action handles checkout internally, so the caller should not run `actions/checkout` before it.

Optional inputs:

- `file`: Path to the Dockerfile (default: `Dockerfile`).
- `python_import`: Name of a Python module, such as `main`, that the built image has to import from its working directory. The image runs on the job's runner with no network and none of the app's settings, so the module must import without them. When the import fails, the digest is not uploaded and the image never gets a tag.

```yaml
name: Publish container

on:
  push:
    tags: ['v*.*.*']

permissions: {}

env:
  REGISTRY_IMAGE: ghcr.io/owner/repo

jobs:
  build:
    runs-on: ${{ matrix.runner }}
    permissions:
      contents: read
      packages: write  # to push image digests to GHCR
    strategy:
      matrix:
        platform:
          - linux/amd64
          - linux/arm64
        include:
          - platform: linux/amd64
            runner: ubuntu-26.04
          - platform: linux/arm64
            runner: ubuntu-26.04-arm
    steps:
      - name: Log in to GHCR
        env:
          GHCR_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: printf '%s' "$GHCR_TOKEN" | docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin
      - uses: iwamot/actions/docker-build-digest@<sha> # vX.X.X
        with:
          registry_image: ${{ env.REGISTRY_IMAGE }}
          platform: ${{ matrix.platform }}

  merge-and-sign:
    needs: build
    runs-on: ubuntu-latest
    permissions:
      contents: read
      packages: write  # to push the manifest and signatures to GHCR
      id-token: write  # to mint OIDC tokens for cosign and attest
      attestations: write  # to write the provenance attestation
      artifact-metadata: write  # to record artifact metadata for the attestation
    steps:
      - name: Log in to GHCR
        env:
          GHCR_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: printf '%s' "$GHCR_TOKEN" | docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin
      - uses: iwamot/actions/docker-merge-and-sign@<sha> # vX.X.X
        with:
          registry_image: ${{ env.REGISTRY_IMAGE }}
```

### `docker-merge-and-sign`

Consumes per-platform digest artifacts (produced by `docker-build-digest`), pushes a multi-arch manifest list to the registry, signs the image with cosign (keyless via OIDC), attaches a SPDX-JSON SBOM as a signed attestation, and uploads a SLSA build provenance attestation via `actions/attest@v4`. By default, tags are generated by `docker/metadata-action` with `type=semver,pattern={{version}}`, and `latest` is added automatically by the action's `flavor: latest=auto` default.

The caller must log in to the target registry before invoking this action and must grant `id-token: write`, `attestations: write`, and `artifact-metadata: write`.

Optional inputs:

- `tags`: Tags input forwarded to `docker/metadata-action` (default: `type=semver,pattern={{version}}`). Override when the action needs to run outside of a semver tag push (e.g., from a self-test workflow).

See the complete GHCR workflow in the [`docker-build-digest` example](#docker-build-digest), which builds both platforms before merging and signing.

### `go-publish`

Run `goreleaser release --clean` against the caller's repository for the pushed tag. The caller's `.goreleaser.yaml` controls what gets built and how it is uploaded to the GitHub Release. This action handles checkout (with `fetch-depth: 0` so goreleaser can read the full tag history) and mise setup internally, so the caller should not run `actions/checkout` or `jdx/mise-action` before it.

Expects the caller's `mise.toml` to provide `goreleaser` (and any toolchain its build needs, e.g. `go`). Pair with `release-draft` and `release-publish` to manage the surrounding draft → publish lifecycle; configure `.goreleaser.yaml` with `release.use_existing_draft: true` so goreleaser uploads artifacts to the draft created upstream by `release-draft`.

```yaml
name: Release

on:
  push:
    tags: ['v*']

permissions: {}

jobs:
  release:
    runs-on: ubuntu-latest
    permissions:
      contents: write  # to manage the GitHub Release lifecycle
      id-token: write  # to mint OIDC token for attestation
      attestations: write  # to write the provenance attestation
      artifact-metadata: write  # to record artifact metadata for the attestation
    steps:
      - uses: iwamot/actions/release-draft@<sha> # vX.X.X
      - uses: iwamot/actions/go-publish@<sha> # vX.X.X
      - uses: iwamot/actions/release-publish@<sha> # vX.X.X
```

### `homebrew-tap-pr`

Run after `go-publish` in the same job, so the cask GoReleaser wrote under `dist/` is still on the runner. The action mints a token for a GitHub App installed on `iwamot/homebrew-tap`, commits `Casks/<cask_name>.rb` to a fresh branch, opens a pull request, and enables auto-merge. `cask_name` defaults to the caller repository name. If the runner restricts egress, allow `api.github.com:443`.

```yaml
name: Release

on:
  push:
    tags: ['v*']

permissions: {}

jobs:
  release:
    runs-on: ubuntu-latest
    permissions:
      contents: write  # to manage the GitHub Release lifecycle
      id-token: write  # to mint OIDC token for attestation
      attestations: write  # to write the provenance attestation
      artifact-metadata: write  # to record artifact metadata for the attestation
    steps:
      - uses: iwamot/actions/release-draft@<sha> # vX.X.X
      - uses: iwamot/actions/go-publish@<sha> # vX.X.X
      - uses: iwamot/actions/homebrew-tap-pr@<sha> # vX.X.X
        with:
          app_client_id: ${{ secrets.HOMEBREW_TAP_APP_CLIENT_ID }}
          app_private_key: ${{ secrets.HOMEBREW_TAP_APP_PRIVATE_KEY }}
      - uses: iwamot/actions/release-publish@<sha> # vX.X.X
```

### `mise-validate`

Expects a `mise.toml` with `min_version` at the caller's repository root and a `validate.sh` script. This action handles checkout internally, so the caller should not run `actions/checkout` before it.

Besides the tools mise installs, three caches apply when the repository has the files they are for. A repository with a `go.mod` caches Go's build cache, one for each Go version; this case expects `go` in `mise.toml`. A repository with a `Cargo.lock` caches the dependencies' build output of every Cargo project it holds, with `Swatinem/rust-cache`. A repository with a `uv.lock` caches uv's cache directory, pruned with `uv cache prune --ci` so that it keeps the wheels uv built from source and drops the ones it can download again; this case expects `uv` in `mise.toml`.

```yaml
name: Validate

on:
  push:
    branches: [main]
  pull_request:
  workflow_dispatch:

permissions: {}

jobs:
  validate:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: iwamot/actions/mise-validate@<sha> # vX.X.X
```

### `npm-publish`

Install dependencies with `aube`, set the package version from the pushed tag (`refs/tags/vX.Y.Z` → `X.Y.Z`), build, and run `npm publish --provenance --access public`. This action handles checkout internally, so the caller should not run `actions/checkout` before it.

Expects the caller's `mise.toml` to provide `aube` (e.g. `aqua:aubepkg/aube`) and any node/bun toolchain its `aube run build` script needs. The caller must register the calling workflow as a Trusted Publisher on npm and grant `id-token: write` for OIDC provenance. A `production` environment is recommended at the caller's job level.

```yaml
name: Publish

on:
  push:
    tags: ['v*.*.*']

permissions:
  contents: read

jobs:
  publish-npm:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    environment: production
    permissions:
      contents: read
      id-token: write
    steps:
      - uses: iwamot/actions/npm-publish@<sha> # vX.X.X
```

### `release-tag`

For a manual release, pass the caller's `workflow_dispatch` tag input to this action before drafting or publishing. It creates a lightweight `vMAJOR.MINOR.PATCH` tag at the run's default-branch commit. A retry reuses a tag only if it points to that same commit; tags are never moved. Tag-push runs resolve the pushed tag instead. Before creating a tag it waits up to ten minutes for the checks required by active tag rulesets, reports pending checks and their links, asks again when GitHub does not answer, and stops on a failed check. The job needs `contents: write`, `checks: read`, and `statuses: read`. Its timeout must allow the ten-minute wait plus publishing.

Pass `steps.release-tag.outputs.tag` as `tag` to `release-draft`, `release-publish`, and the channel's `cargo-publish`, `npm-publish`, `uv-publish`, or `go-publish` action. The Docker actions also accept `tag`: `docker-build-digest` checks out that tag and both Docker actions include it explicitly in semver metadata, so a manual run keeps versioned image tags and labels. Omit it to retain event-based metadata and custom self-test tags.

The package publishing actions still default to `github.ref_name` for existing tag-push callers. Explicit tags select the checkout and, for npm/Go/crates.io, the published version; the run's GitHub event and OIDC identity remain unchanged.

```yaml
name: Release

on:
  push:
    tags: ['v*.*.*']
  workflow_dispatch:
    inputs:
      tag:
        description: 'Release tag (e.g. v1.2.3)'
        required: true
        type: string

permissions: {}

jobs:
  release:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    permissions:
      contents: write  # to create the tag and manage the GitHub Release
      checks: read
      statuses: read
    steps:
      - uses: iwamot/actions/release-tag@<sha> # vX.X.X
        id: release-tag
        with:
          tag: ${{ inputs.tag || '' }}
      - uses: iwamot/actions/release-draft@<sha> # vX.X.X
        with:
          tag: ${{ steps.release-tag.outputs.tag }}
      - uses: iwamot/actions/release-publish@<sha> # vX.X.X
        with:
          tag: ${{ steps.release-tag.outputs.tag }}
```

### `release-draft`

Create a draft GitHub Release for the pushed tag (`${{ github.ref_name }}`) with GitHub auto-generated notes. Idempotent on re-run: if a draft for the same tag already exists, it is deleted (along with any attached assets) and recreated; if a non-draft Release for the tag exists, the action fails to avoid clobbering a published Release.

Intended to be the first step of a release workflow, paired with a channel-specific publish step (e.g., `goreleaser`, `npm-publish`, `uv-publish`, Docker push) and `release-publish` at the end. The composite uses only `gh` CLI; no checkout required.

```yaml
name: Release

on:
  push:
    tags: ['v*']

permissions: {}

jobs:
  release:
    runs-on: ubuntu-latest
    permissions:
      contents: write
    steps:
      - uses: iwamot/actions/release-draft@<sha> # vX.X.X
      # ... channel-specific publish step ...
      - uses: iwamot/actions/release-publish@<sha> # vX.X.X
```

### `release-upload`

Run after `release-draft` and before `release-publish`. Pass local file paths or glob patterns in `files`, one per line; blank lines are skipped. If a line names an existing file, that file is used as written. Every other line must match at least one file before the upload starts. A file with a `#` in its path is refused, since `gh` reads what follows as a label. Pass the resolved `tag` when using `release-tag`. Same-name assets are replaced so a job can retry after a partial upload. The caller needs `contents: write`. If the runner restricts egress, allow `api.github.com:443` and `uploads.github.com:443` for the upload.

```yaml
name: Release

on:
  push:
    tags: ['v*']

permissions: {}

concurrency:
  group: ${{ github.workflow }}-${{ github.ref_name }}
  cancel-in-progress: false

jobs:
  release:
    runs-on: ubuntu-latest
    permissions:
      contents: write  # to draft the release, attach files, and publish
    steps:
      - uses: actions/checkout@<sha> # vX.X.X
        with:
          persist-credentials: false
      - run: git archive --format=zip --output=project.zip HEAD
      - uses: iwamot/actions/release-draft@<sha> # vX.X.X
      - uses: iwamot/actions/release-upload@<sha> # vX.X.X
        with:
          files: |
            project.zip
            LICENSE
      - uses: iwamot/actions/release-publish@<sha> # vX.X.X
```

### `release-publish`

Flip the draft GitHub Release for the pushed tag (`${{ github.ref_name }}`) to published. Intended as the final step after a channel-specific publish step has succeeded; see the `release-draft` example above for usage shape.

### `uv-publish`

Build the caller's package with `uv`, generate PEP 740 publish attestations for the source distribution and wheel with `astral-sh/attest-action`, and upload both packages and attestations to PyPI via `uv publish` and Trusted Publishing. This action handles checkout internally, so the caller should not run `actions/checkout` before it.

The caller must register the calling workflow as a Trusted Publisher on PyPI and grant `id-token: write` for OIDC. A `production` environment is recommended at the caller's job level.

Callers that restrict outbound traffic must also allow HTTPS to `fulcio.sigstore.dev`, `rekor.sigstore.dev`, `timestamp.sigstore.dev`, and `tuf-repo-cdn.sigstore.dev` for Sigstore signing. Add these endpoints before upgrading from an action version that only publishes packages. Attestation generation must succeed before publishing proceeds.

```yaml
name: Publish

on:
  push:
    tags: ['v*.*.*']

permissions:
  contents: read

jobs:
  publish-pypi:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    environment: production
    permissions:
      contents: read
      id-token: write
    steps:
      - uses: iwamot/actions/uv-publish@<sha> # vX.X.X
```

## Validation

```bash
./validate.sh
```

The self-test workflow locks its direct action dependencies and the dependencies of same-repository `$/` actions in `.github/workflows/actions.lock`. Renovate's native GitHub Actions manager regenerates the lockfile when updating action references in the workflow or local action manifests. The shared `gha-lint` task, called by `validate.sh`, verifies the lockfile against GitHub.

After manual changes to action references or workflows, regenerate the lockfile with [gh-actions-lock](https://github.com/github/gh-actions-lock) and run `mise run gha-lint` to verify it.
