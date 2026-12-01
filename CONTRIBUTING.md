# Contributing

## Local setup

Use uv 0.12.23 or newer, as specified by `tool.uv.required-version` in
`pyproject.toml`.
Install dependencies from the lockfile:

```bash
uv sync --frozen
```

The default dependency groups include development tools and YAGA policy tooling.
CI runs `tests/policy` in the repository-policy job and excludes the `policy`
group from runtime compatibility jobs, keeping YAGA's Pydantic requirement
independent of this library's supported minimum versions.

Run checks after committing the candidate changes. `make ci` includes YAGA's
committed-tree checks and workflow lint, which requires Docker with Linux
containers:

```bash
make ci
```

To use a compatible uv without changing a global installation, run
`uv tool run --from "uv>=0.12.23" uv run make ci`.

## Development commands

- `make format`: format with Ruff.
- `make lint`: lint and auto-fix with Ruff.
- `make typecheck`: run `ty` plus the external mypy consumer contract.
- `make dead-code`: scan production code with Vulture and reviewed local exceptions.
- `make test`: run the test suite.
- `make docs-build`: build the documentation site.
- `make policy-check`: audit YAGA policy schemas, then run workflow and committed repository policies;
  set `REVISION` to inspect a different commit (default: `HEAD`).
- `make workflow-lint`: lint workflows with YAGA's pinned actionlint image.
- `make commit-check`: validate one commit with YAGA (`REVISION=HEAD`).
- `make change-check`: require changed tests alongside changed Python source
  (`RANGE=origin/main...HEAD`). This checks paths, not test effectiveness.

Repository policy lives in `.yaga/checks/repository.toml` and the referenced
`.yaga/*-policy.toml` files. These policies and `.yaga.toml` require YAGA `>=0.7.0`,
matching the locked development dependency. Run
`uv run --frozen yaga policy check --strict` to validate their schemas and reject
deprecated versions. The repository plan uses schema version 2; the individual
policies retain schema version 1, as in the YAGA repository. Snapshot providers
inspect committed modes, paths, blob sizes, and required or forbidden files;
uncommitted edits are not included.
Workflow providers inspect the working files for immutable action references,
permissions, and checkout safety. CI runs these checks against the exact PR head
alongside the existing tests, typing, docs, security audit, and package build.

## Documentation publishing

GitHub's documentation jobs, including the manual **Docs Validation** workflow,
only validate the site build. Read the Docs publishes the site separately using
`.readthedocs.yaml`: `latest` follows `main`, while `stable` follows the latest
release. A failed Read the Docs build leaves the previously published site in
place, even when GitHub's documentation checks pass. Check the
[Read the Docs build history](https://app.readthedocs.org/projects/pydantic-versions/builds/)
when a merged documentation change is not visible.

## Changelog and releases

Record notable changes (`feat`, `fix`, `perf`, user-visible `refactor` or
`chore`, `removed`, and `security`) under `## [Unreleased]` in
`docs/changelog.md` using [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/)
sections (`### Added`, `### Changed`, `### Deprecated`, `### Removed`,
`### Fixed`, `### Security`).

When preparing a release `X.Y.Z`, move the `## [Unreleased]` entries into a new
dated `## [X.Y.Z] - YYYY-MM-DD` section directly below an empty
`## [Unreleased]` heading, update the `[Unreleased]` and `[X.Y.Z]` comparison
links at the bottom of `docs/changelog.md`, update `project.version` in
`pyproject.toml`, and run:

```bash
uv run python scripts/validate_release.py X.Y.Z
```

Coding agents should also read `AGENTS.md` in the repository root for the
persistent checklist covering user-facing documentation updates, changelog
discipline, documentation synchronization, worktree-safe branching, local CI
gates, and Read the Docs release tag synchronization.

## Commits and pull requests

Use [Conventional Commits](https://www.conventionalcommits.org/) for commit
messages and pull request titles:

```text
<type>[optional scope][!]: <imperative summary>
```

Common types are `build`, `chore`, `ci`, `docs`, `feat`, `fix`, `perf`,
`refactor`, `release`, `revert`, `style`, and `test`. Keep the summary short
enough to scan in `git log --oneline`. Use `!` for an intentional breaking
change and add a `BREAKING CHANGE:` footer when the history needs migration
detail.

Treat each retained human-authored logical commit as a portable, PR-grade
change record. Its message must stand on its own in `git log`, mirrors,
archives, and changelog tooling without relying on GitHub metadata. Record:

- the observable change and why it is needed;
- important invariants, boundaries, and non-goals;
- compatibility, migration, rollout, or release impact when applicable;
- exact validation results, or a specific reason validation was not run; and
- useful repository-local modules, tests, ADRs, issues, or documentation.

One large atomic commit is valid. Use proportional detail for small mechanical
changes and keep unrelated changes in separate logical commits.

The tracked [`.gitmessage`](https://github.com/dariuszpanas/pydantic-versions/blob/main/.gitmessage)
template recommends this layout for changes needing detailed context:

```text
<type>[optional scope][!]: <imperative summary>

## Summary

- Describe the observable change and why it is needed.

## Boundaries and compatibility

- Record important invariants, non-goals, and compatibility impact.

## Investigation

- Point to useful repository-local modules, tests, ADRs, issues, or docs.

## Validation

- `<command>`: result
```

YAGA enforces the shared policy in `.yaga.toml`: an allowed lowercase
Conventional Commit type, an optional lowercase scope, a header of at most
100 characters without ending punctuation, and a prose body of at least eight
words. Merge commits are rejected. The four-section template is authoring
guidance; YAGA does not enforce section names or interpret validation claims.
Small changes may use a short explanatory body. Record actual results and keep
multiple independent validation commands in separate Markdown list items.

The required `Commit Messages` workflow uses YAGA 0.7.0's root Action
(`dariuszpanas/yaga@<audited-commit-sha>`, default `check: commit`) with
`trusted-config: .yaga.toml`. Because GitHub blocks `pull_request_target` on
public repositories by default starting December 2, 2026, repository Actions
settings retain an explicit active event policy allowing `pull_request_target`
for `.github/workflows/commit-messages.yml`. It reads committed default-branch policy and
validates the PR title plus every commit in the exact PR range. It fetches PR
objects without executing PR code. The opt-in Dependabot exemption applies to
individual commits after checking event identity, complete Git history,
bot-compatible metadata, and an offline signature against YAGA's pinned GitHub
signing key. In trusted mode, the exemption also requires a same-repository
`dependabot/` branch.
Unsigned commits and human additions receive normal message validation; mixed
pull requests also have their title checked. If the trusted `gpgv` executable
is unavailable or signature verification fails, normal checks run. All other
CI checks still run. Local `yaga commit check` never infers a bot exemption from
author names, branches, or generated message text.

Wrap ordinary commit prose at about 72 characters so terminal history stays
readable. This wrapping guidance does not apply to PR descriptions, which should
use natural Markdown. URLs, complete Markdown tables, generated dependency
metadata, and recognized Git trailers do not need artificial wrapping.

Install the tracked template for this checkout or worktree:

```bash
git config extensions.worktreeConfig true
git config --worktree commit.template "$(git rev-parse --show-toplevel)/.gitmessage"
git config --worktree core.commentChar ";"
```

The comment-character setting preserves the `##` headings when Git opens
the template; instructional comments begin with `;` and are removed by Git.
Keep these settings worktree-scoped: `--local` writes shared repository config
and can make one linked checkout use another checkout's template path.

A PR should explain the problem and approach, call out compatibility or release
impact, list aggregate validation results, and link its issue with
`Closes #<number>` when appropriate. Issue links and PR descriptions supplement
commit messages; they are not the only place durable commit context should live.
Keep the material facts aligned while formatting each surface for its reader.

Before pushing, fetch and inspect the exact history the PR would retain:

```bash
git fetch origin
git log --format=fuller origin/main..HEAD
uv run --frozen yaga commit check --range origin/main..HEAD
make change-check
```

Compare every material commit body with the PR description. Fold `fixup!` and
`squash!` commits, CI or review repairs, formatting-only follow-ups, and other
development iterations into the logical commit they correct. Preserve genuinely
independent changes as focused commits with their own descriptive bodies. Push a
rewritten branch with `--force-with-lease`, never an unconditional force push.

When a PR intentionally retains more than one logical commit, prefer a rebase
merge so those commits remain visible. Do not squash independent changes merely
to make a PR appear smaller.

Avoid transient process context in durable history. Do not record private
planning conversations, temporary scaffolding sources, secrets, run-specific
identifiers, or who requested the work unless that fact is part of the product
or operational contract.

Example:

```text
feat: add versioned schema API

## Summary

- Register ordered schema versions and generate historical wire models from
  the current Pydantic model.

## Boundaries and compatibility

- Keep schema labels opaque and leave YAML parsing to callers.

## Investigation

- Document the legacy fallback and Django Ninja inspection boundary.

## Validation

- `uv run make ci`: passed.
- Strict docs and package build: passed.
```
