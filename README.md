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
Each module is declared in the configuration with its remote `url`, the `path` of its checkout (resolved relative to the project root; absolute paths are accepted as-is), and one or more named refs, each naming exactly one git pin (`ref` or `sha`).
`url` can also be a local filesystem path, which is handy for testing or for monorepo layouts.

Named **groups** select one ref per module, so a project can switch whole sets of vendored modules between versions with one command while every checkout keeps its stable path.
Each checkout is a git worktree of a per-module cache under `.git/foxy-project/cache/`. Group switching runs offline when both shas are cached.

### Configuration

The modules section lives in a single file: `[tool.foxy-project.modules]` in `pyproject.toml` or `[modules]` in `foxy-project.toml`.
Declaring it in both files is an error, and nothing merges across files.

```toml
# foxy-project.toml
default-group = "release"

[modules.shared]
url = "https://github.com/example/shared.git"
path = "vendor/shared"
refs = { v1 = { ref = "v1.2.3" }, pinned = { sha = "65c1c1f0e2d3b4a5968778695a4b3c2d1e0f9a8b" } }

[modules.demo]
url = "https://github.com/example/demo.git"
path = "vendor/demo"
refs = { v1 = { ref = "v0.1.0" } }

[groups]
release = { shared = "v1", demo = "v1" }
dev = { shared = "pinned", demo = "v1" }
```

- Each module declares a `refs` table mapping a ref name to `{ ref = "..." }` or `{ sha = "..." }`: exactly one of the two per entry, and ref names are unique within a module.
- Every group names every declared module exactly once; unknown module or ref names are errors, and group names are unique.
  Ref and group names live in separate namespaces: the same name can be both.
- `default-group` names an existing group, in the same file.
- The configuration is validated on every read: `list`, `lock`, `sync`, and `check` all fail on an invalid configuration with an actionable message.

### Commands

All nine commands are fully scriptable — every parameter is a flag or argument, there are no interactive prompts:

- `foxy-project modules add NAME --name REFNAME (--ref REF | --sha SHA) [--url URL] [--path PATH] [--pyproject]` declares or updates a module ref:
  - `--url` and `--path` are required only when the module does not exist yet; when given for an existing module they must match the declaration;
  - re-adding an existing ref name updates its pin in place;
  - `add` never syncs: it writes the config, resolves the lock entry, and stops. On any failure, the config file and `foxy-project.lock` are restored byte for byte;
  - the module is auto-added to every existing group with the new ref, printing every group touched; the first `add` creates a `default` group holding the new module and sets `default-group = "default"`.
- `foxy-project modules add group GROUP --module NAME=REF [--module ...]` creates or replaces a group mapping; the mapping must name every declared module.
- `foxy-project modules edit group GROUP --module NAME=REF [--module ...]` updates only the named modules and keeps the rest; the result must still cover every module, or the command fails and writes nothing.
- `foxy-project modules remove NAME [--name REF] [--delete-checkout] [--force]`:
  - `remove NAME --name REF` deletes one ref and its lock entries; it refuses while any group still names the ref, unless `--force` rewrites the groups to drop it, and refuses the module's last ref with a hint to run `remove NAME` instead;
  - `remove NAME` deletes the whole module: drops it from every group and removes all its lock entries. The checkout stays unless `--delete-checkout` removes the checkout directory, the cache under `.git/foxy-project/cache/`, and the `.gitignore` line. That flag refuses a dirty checkout unless `--force` is given.
- `foxy-project modules remove group GROUP` deletes one group; removing the default group transfers `default-group` to another group or clears it when no group remains.
- `foxy-project modules lock [MODULE]` resolves the configured refs into `foxy-project.lock` (committed at the project root): ref pins resolve through `git ls-remote` to the ref tip, peeling annotated tags; sha pins are copied as-is.
  Without `MODULE`, every ref of every module is rewritten; with `MODULE`, every ref of that module is resolved and the rest of the lock is kept.
- `foxy-project modules sync [GROUP]` materializes the group's checkouts from the lock, in place: fetch and checkout at the locked sha of the ref the group selects, refusing a dirty checkout.
  It never re-resolves refs, errors on a missing lock entry, and appends each module path to `.gitignore`.
  Bare `sync` uses the selected group from the local state when present, else `default-group`; `sync GROUP` records GROUP in the local state first, then materializes.
- `foxy-project modules check [--sync]` verifies the active selection only: for each module, the checkout exists, HEAD equals the locked sha of the ref the active selection uses, and the path is not tracked by the parent git repository.
  Unused refs are not checked. Any failure exits 1; dirty working trees are warnings only. `--sync` materializes missing and drifted checkouts from that selection and never rewrites the lock.
- `foxy-project modules list [--groups]` prints one row per module ref: name, ref name, git pin, path, and status (`locked` or `unlocked`).
  The ref the active selection uses is marked with `*` and the selected group is named below the table. `--groups` prints every group's module-to-ref mapping and marks the selected group.

### Local state

The selected group lives in `.git/foxy-project/state.toml` as `[modules] group = "<name>"`, and is never committed.
A state file naming a group that no longer exists or no longer validates fails with a hint naming a valid group.
A project without a `.git` directory fails with a fix hint.

### A full cycle

Add → group → sync → switch → remove:

```console
$ foxy-project modules add demo --name stable --ref v1.0.0 --url https://github.com/example/demo.git --path vendor/demo
added module demo to foxy-project.toml
created group 'default' with demo = stable
set default-group = 'default'
locked demo.stable at 04cf4426d18cbc35e89bb78dffa1d701718e0329

$ foxy-project modules add demo --name edge --ref v0.2.0 --url https://github.com/example/demo.git --path vendor/demo
updated ref demo.edge in foxy-project.toml
group 'default' now pins demo to 'edge'
locked demo.edge at 9ba2741fb6ccd2e34afb9b9f71c38a4b95a19cec

$ foxy-project modules add group release --module demo=stable
added group 'release' with demo = stable

$ foxy-project modules sync
synced demo (edge)

$ foxy-project modules sync release
synced demo (stable)

$ foxy-project modules list
name    ref      pin         path           status
demo    *stable  ref v1.0.0  vendor/demo    locked
demo    edge     ref v0.2.0  vendor/demo    locked
selected group: release

$ foxy-project modules list --groups
group 'default': demo = edge
group 'release' (selected): demo = stable

$ foxy-project modules check
group 'release': all 1 checkout(s) aligned

$ foxy-project modules remove demo
removed demo from foxy-project.toml
removed demo from groups default, release
removed demo from foxy-project.lock
checkout kept at vendor/demo; re-run with --delete-checkout to remove it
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
  add     Add or update a module ref, or a group with 'add group GROUP'.
  check   Verify the active selection against the lock file.
  edit    Edit group mappings.
  list    Show each module ref, or every group mapping with --groups.
  lock    Resolve config refs into foxy-project.lock.
  remove  Remove a module, one of its refs, or a group with 'remove group...
  sync    Materialize checkouts for the selected or named group.
```

The subcommand help:

```console
$ foxy-project modules add --help
Usage: foxy-project modules add [OPTIONS] NAME [GROUP]

  Add or update a module ref, or a group with 'add group GROUP'.

Options:
  --name TEXT        Name of the ref pin to add or update.
  --ref TEXT         Git ref to lock; resolved through git ls-remote.
  --sha TEXT         Commit sha to lock; copied as-is.
  --url TEXT         Git repository url of the module.
  --path TEXT        Checkout path, relative to the project root.
  --module NAME=REF  One module-to-ref entry of the group; repeatable. Only
                     used with 'add group GROUP'.
  --pyproject        Write [tool.foxy-project.modules.NAME] in pyproject.toml
                     instead of [modules.NAME] in foxy-project.toml.
  --help             Show this message and exit.

$ foxy-project modules edit group --help
Usage: foxy-project modules edit group [OPTIONS] GROUP

  Edit one group's module-to-ref mapping.

Options:
  --module NAME=REF  One module-to-ref entry to update; repeatable. The result
                     must still name every declared module.  [required]
  --help             Show this message and exit.

$ foxy-project modules remove --help
Usage: foxy-project modules remove [OPTIONS] NAME [GROUP]

  Remove a module, one of its refs, or a group with 'remove group GROUP'.

Options:
  --name TEXT        Remove only this ref of the module.
  --delete-checkout  Also remove the checkout directory, the module's bare
                     cache under .git/foxy-project/cache/, and its .gitignore
                     line. Refuses a dirty checkout unless --force.
  --force            With --name REF, rewrite the groups that name the ref;
                     with --delete-checkout, delete a dirty checkout as well.
  --help             Show this message and exit.

$ foxy-project modules lock --help
Usage: foxy-project modules lock [OPTIONS] [NAME]

  Resolve config refs into foxy-project.lock.

Options:
  --help  Show this message and exit.

$ foxy-project modules sync --help
Usage: foxy-project modules sync [OPTIONS] [GROUP]

  Materialize checkouts for the selected or named group.

Options:
  --help  Show this message and exit.

$ foxy-project modules check --help
Usage: foxy-project modules check [OPTIONS]

  Verify the active selection against the lock file.

Options:
  --sync  Materialize missing and drifted checkouts from the selection. Never
          rewrites the lock file.
  --help  Show this message and exit.

$ foxy-project modules list --help
Usage: foxy-project modules list [OPTIONS]

  Show each module ref, or every group mapping with --groups.

Options:
  --groups  Print every group's module-to-ref mapping and mark the selected
            group.
  --help    Show this message and exit.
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
