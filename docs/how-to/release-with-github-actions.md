# Release with GitHub Actions

foxy-project ships three composite actions in the `actions/` folder of this repository. Together they generate the changelog, open a pull request, tag the release, and publish it.

## The actions

- `setup-foxy-project` installs the latest foxy-project and adds the command to the PATH.
- `generate-changelog` computes the next version, generates the changelog, commits it on a `version/X.Y.Z` branch, and pushes the branch. It takes an optional `version` input to override the computed version.
- `create-release` creates the tag and the GitHub release from the branch name. It takes a required `token` input and outputs the tag name.

## The workflow pattern

This repository runs the release through two workflows. See [prepare-release.yml](https://github.com/LeMimit/foxy-project/blob/main/.github/workflows/prepare-release.yml) and [create-release.yml](https://github.com/LeMimit/foxy-project/blob/main/.github/workflows/create-release.yml) for working examples.

1. `prepare-release` runs on `workflow_dispatch`. It calls `generate-changelog`, then opens a pull request with the GitHub token.
2. `create-release` runs when a pull request whose head branch starts with `version/` merges and touches `CHANGELOG.md`. It calls `create-release` to tag and release, then builds the package and publishes it to PyPI.

The generated changelog reaches the default branch through a pull request, so branch protection stays in place. The workflows use the automatic `GITHUB_TOKEN`, so you do not create a personal access token.

## Requirements

- The repository setting "Allow GitHub Actions to create and approve pull requests" must be on.
- The `prepare-release` job needs `contents: write` and `pull-requests: write` permissions.
- The `create-release` job needs `contents: write` permissions, and the publish job needs `id-token: write` for trusted publishing.
