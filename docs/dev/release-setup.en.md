# Initial Release Configuration

> Document type: Release Operations Manual / One-time Configuration
> Status: Current
> Platforms: Linux / Windows (release machine and GitHub repository setup)
> Last updated: 2026-12-27
> Audience: Maintainers performing initial releases, migrating release environments, or rebuilding release configurations
>
> Related documentation:
> [`release.md`](release.en.md) (daily release process, access controls, drills, and rollbacks),
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md) (rationale for distribution design),
> [`security-hardening.md`](security-hardening.en.md) (SEC-04/SEC-09/SEC-14 security baselines)

This document applies only to initial releases, migration of release environments, or rebuilding of release configurations; refer to [`release.md`](release.en.md) for step-by-step procedures, access controls, and rollbacks for each release.

---

## 1. Accounts and Project Names

- PyPI Account: Register at <https://pypi.org/account/register/> or log in at <https://pypi.org/account/login/>; 2FA must be enabled and email verification completed;
- TestPyPI is a separate account: register at <https://test.pypi.org/account/register/>;
- Trusted Publishing is used for releases, **no need to log in to PyPI on the terminal**, nor save an API token;
- When rebuilding a release environment or changing the project name, first confirm the name is available (return `404` to indicate availability):

  ```bash
  curl -sS -o /dev/null -w '%{http_code}\n' https://pypi.org/pypi/nas-photosync/json
  ```

---

## 2. PyPI / TestPyPI Trusted Publisher

After logging into PyPI, open <https://pypi.org/manage/account/publishing/> and select "Add a new pending publisher" (if the project does not yet exist), then fill in:

| Field | Value |
|---|---|
| PyPI Project Name | `nas-photosync` |
| Owner | `muziing` |
| Repository name | `nas-photosync` |
| Workflow name | `release.yml` |
| Environment name | `pypi` |

Then log in to <https://test.pypi.org/>, open <https://test.pypi.org/manage/account/publishing/>, use the same project name, Owner, Repository, and Workflow, and fill Environment with `testpypi`.

The Workflow name must be `release.yml` from `.github/workflows/release.yml` and cannot include a path; after the first successful upload, the pending publisher will automatically become the project's Trusted Publisher, so there is no need to create another token.

---

## 3. GitHub Environment, Protected Branches, and Tags

In the repository Settings → Environments, create two environments and enable manual approval:

- `pypi`: Under "Deployment branches and tags," select "Selected branches and tags" and add only the tag rule `v*`; under "Required reviewers," add at least one maintainer to prevent any `v*` tag from being automatically published without manual confirmation;
- `testpypi`: Allow the `master` branch or manual triggering; it is recommended to configure required reviewers as well;
- The environment names must match exactly (case-sensitive) what is entered on the PyPI/TestPyPI pages.

Repository protection (Settings → Branches / Rules / Tags):

- `master` Enable branch protection/ruleset: prohibit force push and deletion; require PRs and approval from at least one maintainer; require CI status checks to pass before merging; required checks cover quality, platform tests, build artifacts, Linux functional smoke, and `Smoke test image variants (no credentials)` from `docker.yml`; `docker.yml` runs on every PR and reports success quickly for unrelated changes so required checks always report;
- Add tag protection rule `v*` (or ruleset): only maintainers can create/update/delete release tags, and moving or deleting released tags is prohibited; release tags and release commits should prioritize GPG/SSH signatures (`git tag -s vX.Y.Z`), and verify locally using `git tag -v vX.Y.Z`;
- The release workflow will check in the `build` job that the tag commit is an ancestor of `origin/master`, and verify that the tag matches the `pyproject.toml` / `core/version.py` versions; this does not replace repository-level branch protection and tag protection and both must be configured together;
- GitHub Actions and uv dependencies are checked weekly by Dependabot, and all auto-updated PRs must be manually reviewed for diffs before merging; pre-commit hooks `rev` and `additional_dependencies` are outside the scope of Dependabot and require regular manual inspection. The supply chain baseline is detailed in [`security-hardening.md`](security-hardening.en.md) SEC-04.

---

## 4. Local Tools and Supply Chain Key Points

```bash
uv --version                  # Version 0.13.14 is recommended, consistent with the fixed version in CI/setup-uv
uv run --locked twine --version
gh --version                  # Optional, used to view workflow execution
```

Release operations must comply with the following supply chain requirements (design rationale see [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md) §6 and [`security-hardening.md`](security-hardening.en.md) SEC-04/SEC-09/SEC-14):

- GitHub Actions must use `uses:` fixed, complete 40-character commit SHAs (keeping version numbers in comments); floating `@vN` / `@release/...` references are prohibited. Dependabot update PRs must be manually reviewed.
- `twine` is in the `dev` dependency group and locked by `uv.lock`; use `uv run --locked twine check dist/*`; temporary resolution of `uvx twine` is prohibited.
- `[build-system]` exact pinning `uv_build==0.13.16`, dev group synchronization is pinned and hashes are recorded by `uv.lock`: first `uv sync --locked` then `uv build --no-build-isolation` (PEP 517 isolates builds from reading `uv.lock`); CI `setup-uv` pins `version: "0.13.14"`;
- Runtime dependency declarations are compatible with the upper bound and locked to the tested version by `uv.lock`; the pre-commit hook `rev` uses a fixed SHA, and `additional_dependencies` matches the exact version of `uv.lock`;
- The release `build` job generates `SHA256SUMS` artifacts, which are reviewed with `sha256sum -c` before the `publish-*` job is published; the checksum is not placed in `dist/` to avoid accidental upload by the PyPI publishing action;
- The Dockerfile base image uses a fixed `tag@sha256:` digest (retaining the tag for version identification); during upgrades, first verify the upstream index digest using `docker buildx imagetools inspect <image:tag>`, then synchronize updates to `Dockerfile` and `tests/integration/test_docker_assets.py`; when the mirror overrides build-args, `@sha256:` must also be preserved;
- `docker.yml` Pushes images only when a `v*` tag is provided; before pushing, verifies that the tag commit resides in the `origin/master` history and that versions match. For stable releases, update `:<version>`, `:<major>.<minor>`, `:latest`; for pre-release versions, publish only explicit pre-release tags and do not move `latest`. The provenance (`mode=max`) and SBOM attestation parameters must not be removed. See [`design/docker-deployment-design.md`](design/docker-deployment-design.en.md) for container permission models and image inspection.
