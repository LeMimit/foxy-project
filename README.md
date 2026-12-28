# 🦊 Foxy project

Foxy-project turns your conventional commits into a changelog and a version, so you skip the time-consuming release work.

Git submodules are tedious to manage! Foxy-project replaces them with modules that live in your tree, and switching versions takes one command.

[![PyPI - Version](https://img.shields.io/pypi/v/foxy-project.svg?logo=pypi&label=PyPI&logoColor=gold)](https://pypi.org/project/foxy-project/) [![PyPI - Downloads](https://img.shields.io/pypi/dm/foxy-project.svg?color=blue&label=Downloads&logo=pypi&logoColor=gold)](https://pypi.org/project/foxy-project/) [![PyPI - Python Version](https://img.shields.io/pypi/pyversions/foxy-project.svg?logo=python&label=Python&logoColor=gold)](https://pypi.org/project/foxy-project/) [![linting - Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff) [![License - MIT](https://img.shields.io/badge/license-MIT-9400d3.svg)](https://spdx.org/licenses/)

> [!IMPORTANT]
> Foxy-project is a fork of [auto-changelog](https://github.com/KeNaCo/auto-changelog), which is no longer maintained. Maintenance and issue responses are best effort, and not every code path carries a test. See [why this fork exists](docs/explanation/why-a-fork.md) and the [contributing guide](CONTRIBUTING.md).

> [!NOTE]
> AI models write the code of foxy-project. Humans write the specifications and review every change before it lands.

## Install

Install foxy-project with [`uv`](https://astral.sh/uv/) to keep it in its own environment:

```console
uv tool install foxy-project
```

If you use pipx instead, run `pipx install foxy-project`.

## Quickstart

Initialize the project at the repository root:

```console
foxy-project init
```

Foxy-project resolves the configuration defaults, shows them, and writes `foxy-project.toml` once you confirm.

Generate the changelog from the commit history:

```console
foxy-project changelog
```

Foxy-project writes `CHANGELOG.md` in the repository root. Add `--unreleased` to include the changes committed after the last tag.

Compute the version from the tags and the commits:

```console
foxy-project version
```

Foxy-project prints the version, such as `1.2.0-dev3`.

For a guided path, see the tutorials: [generate your first changelog](docs/tutorials/first-changelog.md) and [vendor your first module](docs/tutorials/your-first-module.md).

## Features

Foxy-project works with any git repository, Python or not.

- **Changelog.** Every conventional commits becomes a release note, grouped by type and scope.
- **Version.** The commit history computes the next number, in PEP 440, SemVer, or calendar format.
- **Commit checks.** Validate one message against the changelog parser.
- **Modules.** Keep external git repositories in your project tree, with named refs, groups, and a lock file.
- **GitHub Actions.** Three composite actions automate the changelog, the tag, and the release.

## Documentation

### Tutorials

- [Generate your first changelog](docs/tutorials/first-changelog.md)
- [Vendor your first module](docs/tutorials/your-first-module.md)

### How-to guides

- [Initialize a project](docs/how-to/initialize-a-project.md)
- [Add a module](docs/how-to/add-a-module.md)
- [Remove a module](docs/how-to/remove-a-module.md)
- [Switch module versions](docs/how-to/switch-module-versions.md)
- [Handle nested modules](docs/how-to/handle-nested-modules.md)
- [Filter module checkouts](docs/how-to/filter-module-checkouts.md)
- [Migrate from git submodules](docs/how-to/migrate-from-submodules.md)
- [Keep an existing changelog](docs/how-to/keep-existing-changelog.md)
- [Validate a commit message](docs/how-to/validate-commit-messages.md)
- [Release with GitHub Actions](docs/how-to/release-with-github-actions.md)

### Reference

- [Configuration](docs/reference/configuration.md)
- [Command line interface](docs/reference/cli.md)
- [Version schemes](docs/reference/version-schemes.md)
- [Modules](docs/reference/modules.md)

### Explanation

- [Why this fork exists](docs/explanation/why-a-fork.md)
- [How modules work](docs/explanation/how-modules-work.md)

## Development

Install [`uv`](https://astral.sh/uv/) and [`pre-commit`](https://pre-commit.com/) on your PATH, for example with `uv tool install pre-commit`, then use the provided justfile:

```console
just install                                 # install all dependencies
just test                                    # run all tests
just test tests/modules                      # run the tests in one folder
just test tests/changelog/test_presenter.py  # run one test file
just lint                                    # lint every file with pre-commit
just lint src/foxy_project                   # lint specific files
```

## License

MIT. See [LICENSE](LICENSE).
