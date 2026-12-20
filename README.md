# 🦊 Foxy project

> [!IMPORTANT]
> This repository is a fork of [auto-changelog](https://github.com/KeNaCo/auto-changelog).
> I decided to do it because auto-changelog is not maintained anymore and I need some changes for my personal usage.
> I will publish these changes for everyone to use but I do not promise to answer to feature request and bug fixes.
>
> **Sadly I do not have time to provide steps to contribute and not everything will be tested.**

| | |
| --- | --- |
| Package    |  [![PyPI - Version](https://img.shields.io/pypi/v/foxy-project.svg?logo=pypi&label=PyPI&logoColor=gold)](https://pypi.org/project/foxy-project/) [![PyPI - Downloads](https://img.shields.io/pypi/dm/foxy-project.svg?color=blue&label=Downloads&logo=pypi&logoColor=gold)](https://pypi.org/project/foxy-project/) [![PyPI - Python Version](https://img.shields.io/pypi/pyversions/foxy-project.svg?logo=python&label=Python&logoColor=gold)](https://pypi.org/project/foxy-project/)  |
| Meta   | [![Hatch project](https://img.shields.io/badge/%F0%9F%A5%9A-Hatch-4051b5.svg)](https://github.com/pypa/hatch) [![linting - Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff) [![types - Mypy](https://img.shields.io/badge/types-Mypy-blue.svg)](https://github.com/python/mypy) [![License - MIT](https://img.shields.io/badge/license-MIT-9400d3.svg)](https://spdx.org/licenses/)  |

A tool which generates a changelog and manage version for any git repository using [`conventional commits`](https://www.conventionalcommits.org/en/v1.0.0/) specification.

- [Installation](#installation)
- [Changelog generation](#changelog-generation)
  - [Add to an existing changelog](#add-to-an-existing-changelog)
- [Version management](#version-management)
  - [pep440-conventional-commit-foxy](#pep440-conventional-commit-foxy)
  - [semver-conventional-commit-foxy](#semver-conventional-commit-foxy)
  - [calendar-conventional-commit-foxy](#calendar-conventional-commit-foxy)
- [Modules](#modules)
- [Configuration](#configuration)
  - [Python project](#python-project)
  - [Hatch](#hatch)
  - [Other projects](#other-projects)
  - [Available configurations](#available-configurations)
- [Github actions](#github-actions)
- [Command line interface](#command-line-interface)
  - [foxy-project changelog](#foxy-project-changelog)
  - [foxy-project check](#foxy-project-check)
  - [foxy-project modules](#foxy-project-modules)
  - [foxy-project version](#foxy-project-version)

## Installation

It is recommanded to install this tool with [`pipx`](https://github.com/pypa/pipx) to install it in a isolated environments:

```console
pipx install foxy-project
```

### For development

Install [`uv`](https://astral.sh/uv/) and use the provided justfile:

```console
curl -LsSf https://astral.sh/uv/install.sh | sh
just install    # install all dependencies
just test       # run tests
just lint       # run linting
just type-check # run type checking
```

## Changelog generation

Runnning the following command in the working environment will generate the project's changelog according to its commit history.

```console
foxy-project changelog
```

### Add to an existing changelog

If you’d like to keep an existing changelog below your generated one, just add `<!-- foxy-changelog-above -->` to your current changelog.
The generated changelog will be added above this token, and anything below will remain.

> [!TIP]
> This is quite useful when changing the tag pattern (e.g. from semver to calendar) used to version a project or to help keeping an old manually generated changelog when integrated conventional commit to a project.

## Version management

`foxy-project` is providing support to automatically generate the version of your python project according to its commit history.

The management is based on [setuptools_scm](https://github.com/pypa/setuptools_scm) and [conventional commit](https://www.conventionalcommits.org/en/v1.0.0/).

As defined in the conventional commit specification:

>- The type `feat` MUST be used when a commit adds a new feature to your application or library.
>- The type `fix` MUST be used when a commit represents a bug fix for your application.

Runnning the following command in the working environment will print the project's version the according to its commit history.

```console
foxy-project version
```

> [!TIP]
> It is also possible to generate a file with the generated version. This behavior is deactivated by default.
>
> Use the `version_file` and `version_file_template` option to configure the generation.
> Embedded templates for `.py` and `.txt` are available. A custom template needs to be provided for other type of file.

`foxy-project` is providing three version schemas which control how the version is incremented.

### pep440-conventional-commit-foxy

Based on [PEP440](https://peps.python.org/pep-0440/). Selected by default.

Logic:

A commit with `feat` type activates an increment of the minor, otherwise all other types will activate an increment of the patch.
Then appends `.devN` where `N` is the distance between the current commit and the previous tag.

> [!WARNING]
> Breaking changes and pre-release is not supported yet.

### semver-conventional-commit-foxy

Based on [semver](https://semver.org/lang/fr/).

Logic:

A commit with `feat` type activates an increment of the minor, otherwise all other types will activate an increment of the patch.
Then appends `-devN` where `N` is the distance between the current commit and the previous tag.

> [!WARNING]
> Breaking changes and pre-release with other name than `dev` is not supported yet.

### calendar-conventional-commit-foxy

To manage version based on the calendar. Based on ([calver](https://calver.org/)).
The supported convention is YYYY.MM.Patch with Patch a number not 0-padded starting to 1. (example: 2024.01.1).

Logic:

A commit with `feat` type activates an increment of the montg, otherwise all other types will activate an increment of the patch.
The year is automatically incremented at the end a year.
Then appends `.devN` where `N` is the distance between the current commit and the previous tag.

## Modules

`foxy-project` can vendor external git repositories into your project tree, as an alternative to git submodules.
Each module is declared in the configuration with its remote `url`, a pin (`ref` or `sha`, exactly one of them), and the `path` of its checkout, resolved relative to the project root (absolute paths are accepted as-is).
`url` can also be a local filesystem path, which is handy for testing or for monorepo layouts.

### Configuration

```toml
# pyproject.toml
[tool.foxy-project.modules]

[tool.foxy-project.modules.shared]
url = "https://github.com/example/shared.git"
ref = "v1.2.3"              # a ref, resolved to the tip SHA at lock time
path = "vendor/shared"

[tool.foxy-project.modules.pinned]
url = "https://github.com/example/pinned.git"
sha = "65c1c1f0e2d3b4a5968778695a4b3c2d1e0f9a8b"  # an exact commit
path = "vendor/pinned"
```

The same entries can be declared under `[modules.<name>]` in `foxy-project.toml`.

### Locking and checkouts

- `foxy-project modules lock [NAME]` resolves the config entries into `foxy-project.lock` (committed at the project root):
  `ref` entries resolve through `git ls-remote` to the ref tip, peeling annotated tags; `sha` entries are copied as-is.
  Without `NAME`, the whole lock is rewritten; with `NAME`, only that entry is updated and the rest is kept.
- `foxy-project modules sync [NAME]` materializes the checkouts from the lock: a plain git clone, shallow first with a full-fetch fallback, detached at the locked SHA.
  It never re-resolves refs, refuses to move a dirty checkout, errors on a missing or stale lock, and appends each materialized module path to `.gitignore`.
- `foxy-project modules check [--sync]` verifies the full chain: the checkout exists, HEAD equals the lock SHA, the lock SHA equals the config SHA for `sha` entries, and the module path is not tracked by the parent git repository.
  Any failure exits 1; dirty working trees are warnings only. `--sync` materializes missing and drifted checkouts from the lock, then re-verifies — it never rewrites the lock.
- `foxy-project modules list` prints a status table: name, ref or sha, path, and status (aligned, drifted, missing, dirty, lock stale, lock missing).

### Adding and removing modules

The two lifecycle commands are fully scriptable — every parameter is a flag or argument, there are no interactive prompts:

- `foxy-project modules add NAME --url URL --path PATH (--ref REF | --sha SHA) [--force] [--no-sync] [--pyproject]` declares a module and brings it to a synced checkout:
  - exactly one of `--ref` or `--sha` is required, validated before anything is written, together with a rejection of a `--path` already used by another module;
  - the entry is written to `[modules.NAME]` in `foxy-project.toml` (the file is created when absent), or to `[tool.foxy-project.modules.NAME]` in `pyproject.toml` with `--pyproject`;
  - the lock entry is always resolved into `foxy-project.lock` — refs through `git ls-remote` with annotated tags peeled, shas copied as-is — there is no flag to skip the lock;
  - the checkout is materialized and appended to `.gitignore` unless `--no-sync`;
  - an existing name exits 1; `--force` turns the command into a partial update: only the given flags overwrite fields, `--sha` clears a previous `ref` and `--ref` clears a previous `sha`, and the merged entry must still hold exactly one of ref/sha;
  - on any failure (unknown ref, path collision, lock or sync error), the config file and `foxy-project.lock` are restored to their pre-command state byte for byte, and the command exits 1 naming the cause and a fix hint.
- `foxy-project modules remove NAME [--delete-checkout] [--force]` deletes the config entry (searched across both config files) and its `foxy-project.lock` entry:
  - the checkout directory and its `.gitignore` line stay on disk;
  - `--delete-checkout` additionally removes the directory and the `.gitignore` line, refusing a dirty checkout unless `--force`;
  - an unknown name exits 1.

A full add → remove cycle:

```console
$ foxy-project modules add demo --url https://github.com/example/demo.git --path vendor/demo --ref v1.0.0
added demo to foxy-project.toml
locked demo at 65c1c1f0e2d3b4a5968778695a4b3c2d1e0f9a8b
synced vendor/demo

$ foxy-project modules remove demo --delete-checkout
removed demo from foxy-project.toml
removed demo from foxy-project.lock
deleted checkout vendor/demo
```

### Migrating from git submodules

There is no migration command: remove the submodule manually (`git submodule deinit -f <path>`, `git rm <path>`, then clean up `.gitmodules` and the `.git/config` entries).
If a leftover submodule gitlink remains in the index, `foxy-project modules check` reports the path as tracked and exits 1.

## Configuration

`foxy-project` can be configured thanks to its command line or configuration files (`foxy-project.toml` or `pyproject.toml`).

Configurations files are automatically looked up in the project's folder but custom path can always to passed to the command line.

Configurations from different sources are considered with an defined order.
Commande line options overrides configurations from `foxy-project.toml` which overrides configurations from `pyproject.toml`.

### Python project

`pyproject.toml` is supported and is the recommanded way to configure python projects.

### Python projects (pyproject.toml)

`foxy-project` works with any Python project using `pyproject.toml`. It uses [setuptools_scm](https://github.com/pypa/setuptools_scm) under the hood for version detection.

Changelog generation can be configured in a `tool.foxy-project.changelog` section:

```toml
[tool.foxy-project.changelog]
tag_pattern = "semver"
```

Version management can be configured in a `tool.foxy-project.version` section:

```toml
[tool.foxy-project.version]
version_scheme = "semver-conventional-commit-foxy"
local_scheme = "no-local-version"
```

### Other projects

`foxy-project.toml` is the recommanded way.

The following configuration block can be added to the `foxy-project.toml` file.

```toml
[changelog]
tag_pattern = "semver"

[version]
local_scheme = "no-local-version"
```

### Available configurations

```toml

# Changelog configuration

[changelog]
# foxy-project.toml

[tool.foxy-project.changelog]
# pyproject.toml
gitlab=false
github=true
title="Changelog"
description="description"
output="CHANGELOG.md"
remote="origin"
latest_version=""
unreleased=false
template="compact"
diff_url=""
issue_url=""
issue_pattern=""
tag_pattern="semver"
tag_prefix=""
stdout=false
starting_commit=""
stopping_commit="HEAD"

# Variant emojis (optional)
# Configure emojis to display before variant names in the changelog
[tool.foxy-project.changelog.variants]
api = "📡"
cli = "🖥️"
ui = "🎨"

# Version configuration

[version]
# foxy-project.toml


[tool.foxy-project.version]
# pyproject.toml
version_scheme="semver-conventional-commit-foxy"
# See <https://setuptools-scm.readthedocs.io/en/latest/extending#setuptools_scmlocal_scheme>
local_scheme="node-and-date"
version_file=""
version_file_template=""
relative_to=""
tag_regex=""
parentdir_prefix_version=""
fallback_version=""
```

### Variant Emojis

You can configure emojis to display before variant names in the changelog. This is useful for visually distinguishing between different components or modules of your project.

```toml
[tool.foxy-project.changelog.variants]
api = "📡"
cli = "🖥️"
ui = "🎨"
docs = "📚"
infra = "🏗️"
```

The generated changelog will show:

```markdown
### 📡 api
#### New features 🚀
* add REST endpoint

### 🖥️ cli
#### New features 🚀
* add CLI command
```

Variants without a configured emoji will display without an emoji (backward compatible).

## Github actions

This repository is providing two composite actions to help automate release on Github actions:

- `setup-foxy-project` which set up the lastest version of foxy-project and add the command-line tools to the PATH.
- `generate-changelog` which generate the changelog and commit it on a branch.
- `create-release` which create a tag and the github release of a new version.

You can look at the workflows ([prepare-release](https://github.com/LeMimit/foxy-project/blob/7056bde43b0f0b7ce1d315e51225a0394352a8cf/.github/workflows/prepare-release.yml) and [create-release](https://github.com/LeMimit/foxy-project/blob/7056bde43b0f0b7ce1d315e51225a0394352a8cf/.github/workflows/create-release.yml)) of this project to see how to use them.

The advantage of this process is that it does not interfere with the protection of the default branch and no personal PAT needs to be created.

> [!NOTE]
> You need to allow workflows to create pull request in the settings of the repository.

## Command line interface

You can list the command line options by running `foxy-project --help`:

```console
Usage: foxy-project [OPTIONS] COMMAND [ARGS]...

Options:
  --version  Show the version and exit.
  --help     Show this message and exit.

Commands:
  changelog  Generate a changelog based on the commit history.
  check      Check that a commit message is well formatted for the changelog.
  modules    Manage vendored git modules declared in the project configuration.
  version    View project's version based on the commit history.
```

### foxy-project changelog

You can list the options of `foxy-project changelog` by running `foxy-project changelog --help`:

```console
Usage: foxy-project changelog [OPTIONS]

  Generate a changelog based on the commit history.

Options:
  -c, --config PATH          path to 'pyproject.toml' with foxy-project config
                             or 'foxy-project.toml' , default: looked up in
                             the current or parent directories
  --gitlab                   Set Gitlab Pattern Generation.
  --github                   Set GitHub Pattern Generation.
  -p, --path-repo PATH       Path to the repository's root directory [Default:
                             .]
  -t, --title TEXT           The changelog's title [Default: Changelog]
  -d, --description TEXT     Your project's description
  -o, --output PATH          The place to save the generated changelog
                             [Default: CHANGELOG.md]
  -r, --remote TEXT          Specify git remote to use for links
  -v, --latest-version TEXT  use specified version as latest release
  -u, --unreleased           Include section for unreleased changes
  --template TEXT            specify template to use [compact, lastrelease] or
                             a path to a custom template, default: compact
  --diff-url TEXT            override url for compares, use {current} and
                             {previous} for tags
  --issue-url TEXT           Override url for issues, use {id} for issue id
  --issue-pattern TEXT       Override regex pattern for issues in commit
                             messages. Should contain two groups, original
                             match and ID used by issue-url.
  --tag-pattern TEXT         Specify regex pattern for version tags [semver,
                             calendar, custom-regex]. A custom regex
                             containing one group named 'version' can be
                             specified.
  --tag-prefix TEXT          prefix used in version tags, default: ""
  --stdout
  --starting-commit TEXT     Starting commit to use for changelog generation
  --stopping-commit TEXT     Stopping commit to use for changelog generation
  --debug                    set logging level to DEBUG
  --help                     Show this message and exit.
```

### foxy-project check

Check that a commit message is well formatted for the changelog. The message is
parsed with the exact same logic used to parse the commit history, so a message
that passes this check is well parsed when the changelog is generated.

Use the `--json` flag to get a machine-readable output with the validity flag,
the validation problems and the parsing metadata grouped under a `parsing` key:

```console
$ foxy-project check --json "feat(email/sender): add the sender"

{
  "valid": true,
  "problems": [],
  "parsing": {
    "matched": true,
    "type": "feat",
    "scope": "sender",
    "variant": "email",
    "description": "add the sender",
    "body": "",
    "footer": ""
  }
}
```

The command exits with code `0` when the message is well formatted and `1`
otherwise (including for `--json` output, so the exit code alone is enough to
script validation).

```console
$ foxy-project check "feat(email/sender): add the sender"

Commit message is well formatted.
  type:        feat
  scope:       sender
  variant:     email
  description: add the sender
```

In that case, the violations are printed to stderr:

```console
$ foxy-project check "notknown: add thing"

Commit message is not well formatted:
  - unknown type 'notknown'; expected one of: build, chore, ci, deps, docs, feat, fix, perf, refactor, revert, style, test, tools, version
```

### foxy-project modules

Manage vendored git modules declared in the project configuration.
See the [Modules](#modules) section for the configuration and the command semantics.

```console
Usage: foxy-project modules [OPTIONS] COMMAND [ARGS]...

  Manage vendored git modules declared in the project configuration.

Options:
  --help  Show this message and exit.

Commands:
  add     Add or update a vendored module, then lock and sync it.
  check   Verify module checkouts against the lock file.
  list    Show the status of each vendored module.
  lock    Resolve config entries into foxy-project.lock.
  remove  Remove a module from the config and lock, keeping the checkout.
  sync    Materialize checkouts from foxy-project.lock.
```

### foxy-project version

You can list the options of `foxy-project version` by running `foxy-project version --help`:

```console
Usage: foxy-project version [OPTIONS]

  View project's version based on the commit history.

Options:
  -c, --config PATH               path to 'pyproject.toml' with foxy-project
                                  config or 'foxy-project.toml' , default:
                                  looked up in the current or parent
                                  directories
  -p, --path-repo PATH            Path to the repository's root directory
                                  [Default: .]
  --version-scheme TEXT           Configures how the local version number is
                                  constructed;either an entrypoint name or a
                                  callable. [Default: semver-conventional-
                                  commit-foxy]
  --local-scheme TEXT             Configures how the local version number is
                                  constructed;either an entrypoint name or a
                                  callable. [Default: node-and-date]
  --version-file PATH             A path to a file that gets replaced with a
                                  file containing the current version.
  --version-file-template TEXT    A new-style format string that is given the
                                  currentversion as the version keyword
                                  argument for formatting.
  --relative-to PATH              A file/directory from which the root can be
                                  resolved.
  --tag-regex TEXT                A Python regex string to extract the version
                                  part from any SCM tag.The regex needs to
                                  contain either a single match group, or a
                                  group named version,that captures the actual
                                  version information.
  --parentdir-prefix-version TEXT
                                  If the normal methods for detecting the
                                  version (SCM version, sdist metadata)
                                  fail,and the parent directory name starts
                                  with parentdir_prefix_version,then this
                                  prefix is stripped and the rest of the
                                  parent directory nameis matched with
                                  tag_regex to get a version string.
  --fallback-version TEXT         A version string that will be used if no
                                  other method for detecting the version
                                  worked(e.g., when using a tarball with no
                                  metadata).
  --next                          Use the next possible version instead of the
                                  current one.
  --no-print                      Deactivate the print of the version.
  --no-version-file               Deactivate the generation of the version
                                  file.
  --debug                         set logging level to DEBUG
  --help                          Show this message and exit.
```
