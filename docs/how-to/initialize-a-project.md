# Initialize a project

Write `foxy-project.toml` at the repository root. The file holds the configuration that `foxy-project changelog` and `foxy-project version` read.

## 1. Initialize the project

Create the repository and move into it.

```console
git init my-project
cd my-project
```

Run init and review the resolved values.

```console
foxy-project init
```

Foxy-project prints every resolved value and asks `Write <root>/foxy-project.toml? [Y/n]`. Press Enter to write the file. Any other input cancels with exit code 1 and writes nothing.

A new repository without flags resolves to the folder name as title and the default version settings:

```toml
[changelog]
title = "my-project"
tag_pattern = "semver"

[version]
version_scheme = "semver-conventional-commit-foxy"
local_scheme = "node-and-date"
```

Run the command outside a git repository and it exits with code 1 and hints `git init`.

## 2. Pass values at init time

Every configuration key has a flag. Pass the values you know and review the rest at the prompt:

```console
foxy-project init --version-type calendar --tag-prefix v
```

The written file carries `version_scheme = "calendar-conventional-commit-foxy"`, `tag_pattern = "calendar"`, and `tag_prefix = "v"`, plus the default title and local scheme.

## 3. Customize values afterward

Edit `foxy-project.toml` to change any value. The file accepts every key in the [configuration reference](../reference/configuration.md).

Init refuses to overwrite an existing file. Passing `--force` overwrites it and discards the edits.

## 4. Run init from a script

Pass `--yes` to skip the confirmation prompt. An existing file stays an error, so scripts that re-init pass both flags:

```console
foxy-project init --force --yes
```
