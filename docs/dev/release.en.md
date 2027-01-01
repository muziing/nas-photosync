# Release Process

> Document type: Release Operations Manual
> Status: Current
> Platforms: Linux / Windows (release machine)
> Last updated: 2027-01-01
> Audience: Maintainers, release managers
>
> Related documentation:
> [`release-setup.md`](release-setup.en.md) (Initial release, Trusted Publisher, and repository protection configuration),
> [`security-hardening.md`](security-hardening.en.md) (Security Hardening Baseline and Release Security Gate),
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md) (rationale for distribution design),
> [`development.md`](development.en.md) (development environment, daily access control, and command list),
> [`../user/install-linux-desktop.md`](../user/install-linux-desktop.en.md), [`../user/install-windows.md`](../user/install-windows.en.md)

This document describes only the operational steps for each release. The package name, minimum Python version, product contents, and design rationale for Trusted Publishing and the supply chain can be found in [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md) and [`security-hardening.md`](security-hardening.en.md); initialization of the development environment and complete quality gate commands are in [`development.md`](development.en.md) §2.3; current release Status and version acceptance records are in [`roadmap.md`](roadmap.en.md) and `CHANGELOG.md`. In the example commands, `0.11.0` is a version placeholder and should be replaced with the version for this release during actual execution.

---

## 1. Initial Configuration

When publishing for the first time, migrating to a new publishing environment, or rebuilding the publishing configuration, first complete the following steps as described in [`release-setup.md`](release-setup.en.md):

- PyPI / TestPyPI accounts and Trusted Publisher;
- GitHub Environment (`pypi` / `testpypi`, `master` branch protection, and `v*` tag protection);
- Local tools and supply chain baseline (Action SHA pinning, `uv_build` / `twine` locking, Docker digest process).

Once a repository is configured, these steps do not need to be repeated for each release.

---

## 2. Version and Change Preparation

1. Organize `CHANGELOG.md`: Confirm that the release notes section clearly outlines user-visible changes (unreleased changes can be temporarily noted in `Unreleased`);
2. Confirm that the Chinese documentation in `docs/user/` and `docs/dev/` and the same-directory `.en.md` English mirror have been synchronized;
3. Update version numbers:

   ```bash
   uv version --bump minor     # For example, 0.10.0 -> 0.11.0; select based on actual changes, and automatically update pyproject.toml and uv.lock
   $EDITOR src/nas_photosync/core/version.py   # Synchronize __version__
   ```

   If you manually modify `pyproject.toml`'s `version`, you must also run `uv lock` to update the project version in `uv.lock`; otherwise, `uv sync --locked` / `uv lock --check` will fail.

4. Verify version consistency:

   ```bash
   uv run python devtools/checks/check-version.py
   ```

5. Update the version badge/status line in README (if the version number is hardcoded);
6. Confirm there are no dangling Action references or calls to `uvx` release tools (`tests/test_supply_chain.py` and CI will check);
7. If upgrading the Docker base image or uv image, follow the digest process in [`release-setup.md`](release-setup.en.md) §4 to synchronize updates to `Dockerfile`, tests, and design documents, rebuild the default, WebDAV, and Timezone image variants, and run `devtools/release/check-docker-image.py`; confirm that the release tag rules and provenance/SBOM parameters in `docker.yml` have not been inadvertently removed (`tests/integration/test_docker_assets.py` covers this).

---

## 3. Pre-Release Gatekeeping

Before release, first check the security hardening Status (security gate):

- [ ] Refer to [`security-hardening.md`](security-hardening.en.md) to confirm that all S0 items have been completed;
- [ ] Confirm that the security hardening items applicable to this release (S1/S2 items related to this change) have been completed;
- [ ] If there is a valid reason for postponement, the postponed items, reasons, and risks must be documented in the release record, and the security hardening Status of [`roadmap.md`](roadmap.en.md) and the `CHANGELOG.md` release notes must be updated accordingly.

Do not proceed directly to release if S0 items or currently applicable security items have not been confirmed.

In a clean workspace, first perform the full quality gate of [`development.md`](development.en.md) §2.3 (including `uv sync --locked --group docs`, static checks, full testing, coverage, documentation checks, `mkdocs build --strict` and `pre-commit run --all-files`), then execute the following release-specific steps:

```bash
uv lock --check
uv run --locked pytest tests/test_supply_chain.py -q --no-cov
# When modifying Docker-related files, additionally execute (requires the local Docker daemon; replace the tag with the current version)
uv run --locked pytest tests/integration/test_docker_assets.py -q --no-cov
docker build -t nas-photosync:<version>-local .
docker build --build-arg WITH_WEBDAV=1 -t nas-photosync:<version>-local-webdav .
docker build --build-arg WITH_TIMEZONE=1 -t nas-photosync:<version>-local-timezone .
python3 devtools/release/check-docker-image.py --variant default nas-photosync:<version>-local
python3 devtools/release/check-docker-image.py --variant webdav nas-photosync:<version>-local-webdav
python3 devtools/release/check-docker-image.py --variant timezone nas-photosync:<version>-local-timezone
docker compose -f docker/compose.example.yaml config --quiet
uv build --no-build-isolation
uv run --locked python devtools/release/check-wheel.py dist/*.whl
uv run --locked python devtools/release/check-sdist.py dist/*.tar.gz
uv run --locked twine check dist/*
sha256sum dist/*.whl dist/*.tar.gz > SHA256SUMS
```

`devtools/release/check-wheel.py` checks the required data, prohibited content, and metadata of wheels (name, minimum Python version, version, as well as the `webdav` / `timezone` optional dependencies' `Provides-Extra` / `Requires-Dist` and isolation from base dependencies); `devtools/release/check-sdist.py` checks the required user scripts of sdist, and rejects personal notes, `docs/dev/archive/` process documentation, `devtools/` development scripts, cache, coverage, and database files. When manual review is required:

```bash
unzip -l dist/nas_photosync-*.whl | grep -E 'locales/zh-Hans.json|py.typed|systemd/|udev/'
unzip -l dist/nas_photosync-*.whl | grep -E 'tests/|docs/|scripts/' && exit 1
tar tzf dist/nas_photosync-*.tar.gz | grep -E 'scripts/install-udev.sh|docs/README.md|tests/conftest.py|docker/compose.example.yaml'
tar tzf dist/nas_photosync-*.tar.gz | grep -E 'devtools/' && exit 1
```

Smoke test on clean installation:

```bash
TMP_HOME="$(mktemp -d)"
mkdir -p "$TMP_HOME/photos" "$TMP_HOME/ledger"
HOME="$TMP_HOME" uv tool install --force dist/nas_photosync-*.whl
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --lang zh-Hans --help
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" config init --profile client-local
CONFIG="$TMP_HOME/.config/nas-photosync/config.yaml"
sed -i "s|^    photos_dir: ''\$|    photos_dir: '$TMP_HOME/photos'|" "$CONFIG"
sed -i "s|^    ledger_dir: ''\$|    ledger_dir: '$TMP_HOME/ledger'|" "$CONFIG"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" doctor --offline
```

The basic installation smoke test should confirm that the candidate wheel runs normally and that the corresponding tool environment does not have `httpx` or `timezonefinder` installed. `webdav` and `timezone` are optional extras: during release, the wheel from the candidate `dist/` must be installed in another clean environment with the `[webdav]` and `[timezone]` extras respectively (cannot be installed only from the released version), confirming that the dependencies are installed and commands can be executed normally:

```bash
WHEEL="$(ls dist/nas_photosync-*.whl)"
TMP_HOME="$(mktemp -d)"
HOME="$TMP_HOME" uv tool install --force "$WHEEL"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import httpx"   # Basic installation lacks httpx; import should fail
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import timezonefinder"   # Basic installation lacks timezonefinder; import should fail
HOME="$TMP_HOME" uv tool install --force "${WHEEL}[webdav]"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import httpx"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" config init --profile client-webdav
HOME="$TMP_HOME" uv tool install --force "${WHEEL}[timezone]"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import timezonefinder; from nas_photosync.media.timezone import timezonefinder_available; raise SystemExit(0 if timezonefinder_available() else 1)"
```

The `import httpx` and `import timezonefinder` in basic installation should fail (dependencies absent), but should succeed after installing the corresponding extra. Do not revert to installing the latest version from PyPI.

Windows must at least verify:

```powershell
uv tool install nas-photosync
nasphotosync --version
nasphotosync --help
nasphotosync watch --timeout 1
```

> Real udev / card reader / NAS acceptance still follows `test-plans/`; do not temporarily modify system mounts or run destructive commands before release.

---

## 4. TestPyPI Exercise

1. Manually run `Release` in GitHub Actions, selecting `testpypi` as the target;
2. The workflow will build, validate, and publish to TestPyPI;
3. Verify in a clean environment:

   ```bash
   uv tool install --default-index https://test.pypi.org/simple/ \
     --index https://pypi.org/simple/ --index-strategy unsafe-best-match \
     --force nas-photosync==0.11.0
   nasphotosync --version
   nasphotosync --help
   ```

4. Check the TestPyPI page: README link, license, Python version, categories, file list;
5. If metadata issues are found, revise the code first and bump a pre-release version again (e.g., `0.11.0rc2`), without overwriting uploaded files.

---

## 5. Official Release

1. Confirm that all CIs on `master` pass and the workspace is clean;
2. Tag and push (explicit authorization required for this step):

   ```bash
   git tag -s v0.11.0 -m "NAS PhotoSync 0.11.0"
   git tag -v v0.11.0   # Validate signatures
   git push origin v0.11.0
   ```

   If no signing key is configured locally, `git tag -a` can be used temporarily, but a signing policy should be established as soon as possible and noted in the release record; tag protection rules and environment approval must still be enforced.

3. `release.yml` triggers official PyPI releases only on `push` `v*` tag events, while `workflow_dispatch` (`target=testpypi`) is used solely for dry runs; before building, verify that the tag commit belongs to the `master` history and matches the version, then proceed with build → `twine check` → smoke test to generate `SHA256SUMS`, followed by manual approval in the `pypi` environment and a final review via `sha256sum -c` before publishing to PyPI;
4. The smoke job of `docker.yml` builds and checks the default, WebDAV, and Timezone image variants on PRs touching Docker-related files, manual triggers, and pushed `v*` tags; other PRs only report success quickly to satisfy the required branch protection check; the publish job verifies that the tag belongs to the `origin/master` history and matches the version, then logs into GHCR and builds both the default image and the Timezone variant: stable versions publish the default image as `<version>`, `<major>.<minor>`, and `:latest`, and the Timezone variant as `<version>-timezone`, `<major>.<minor>-timezone`, and `:latest-timezone`, both accompanied by provenance (`mode=max`) and SBOM attestation; pre-release versions (e.g., `v0.11.0rc1`) only publish explicit `:<version>` and `:<version>-timezone` pre-release tags and do not move `:latest`, `:<major>.<minor>`, or their `-timezone` tags; no official `-webdav` tag is published, and the WebDAV extra is enabled only through local `WITH_WEBDAV=1` builds;
5. Write release notes in GitHub Releases based on `CHANGELOG.md`; confirm that the `SHA256SUMS` before and after release matches the `digests.sha256` in the PyPI JSON API;
6. Post-release verification:

   ```bash
   uv tool install --force nas-photosync==0.11.0
   pipx install --force nas-photosync==0.11.0
   nasphotosync --version
   ```

7. Execute `sudo "$(command -v nasphotosync)" system install-udev` once on a Linux desktop plus card insertion synchronization; on headless Linux, preview first using `nasphotosync system install-udev --automount --dry-run`, then install as root and perform real-device verification of automatic read-only mounting and automatic unmounting upon card insertion; execute `watch` once on Windows.

---

## 6. Release Failure and Rollback

| Scenario | Handling |
|---|---|
| Build failure | Fix the code, delete the local tag, and re-tag; do not modify released versions |
| Upload failed, artifact not appearing on PyPI | Rerun the workflow; if the filename already exists, PyPI will reject it, requiring a version bump |
| metadata/README is incorrect | Fix the code and release a patch version; yank old versions from PyPI if necessary |
| Command unavailable after installation | Check `[project.scripts]`, wheel contents, and PATH; release a patch |
| System template error | Fix the template and add tests; users who have already installed should rerun `system install-*` |

PyPI does not allow overwriting uploaded filenames. Any content changes must use a new version number.

---

## 7. Post-release maintenance

- Update the README with current version/status notes, Section 1 of [`roadmap.md`](roadmap.en.md), and the status of the PyPI design document;
- Confirm that `CHANGELOG.md` retains the new version section and update the bottom compare link (clear or remove Section `Unreleased` if present);
- Close related issues/PRs and delete merged local branches;
- Record release details: PyPI version, date, TestPyPI drill results, and real-device acceptance scope.
