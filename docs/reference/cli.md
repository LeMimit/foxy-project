# Command line interface

`foxy-project` reads a git repository and offers four commands.

```console
Usage: foxy-project [OPTIONS] COMMAND [ARGS]...

Options:
  --version  Show the version and exit.
  --help     Show this message and exit.

Commands:
  changelog  Generate a changelog based on the commit history.
  check      Check that a commit message is well formatted for the changelog.
  module     Manage vendored git modules declared in the project configuration.
  version    View project's version based on the commit history.
```

Each command documents its own options. Run `foxy-project COMMAND --help` for the full list. This page describes behavior, exit codes, and output shapes.

## foxy-project changelog

Generates the changelog from the commit history between `starting_commit` and `stopping_commit`. It writes `CHANGELOG.md` by default, or prints to stdout with `--stdout`.

The tag pattern selects which tags close a release: `semver`, `calendar`, or a custom regex with one group named `version`. Use `--unreleased` to include the changes committed after the last tag.

See the [configuration reference](configuration.md) for every option and default.

## foxy-project check

Validates one commit message with the same parser the changelog generator uses.

```console
Usage: foxy-project check [OPTIONS] MESSAGE
```

The command exits with code 0 when the message is well formatted and with code 1 otherwise, including with `--json` output. The exit code alone is enough to script validation.

`--json` prints a validity flag, the validation problems, and the parsing metadata:

```json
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

The human-readable output prints the parsed type, scope, variant, and description, or the violations on stderr. See [Validate a commit message](../how-to/validate-commit-messages.md) for the message grammar.

## foxy-project version

Prints the version computed from the tags and the commit history. The default scheme is `semver-conventional-commit-foxy`. See [Version schemes](version-schemes.md) for the three schemes.

- `--next` prints the next possible version instead of the current one.
- `--no-print` suppresses the printed version.
- `version_file` writes the version to a file. Generation is off unless you configure it.

## foxy-project module

Manages vendored git modules declared in the project configuration. The group has seven subcommands.

| Subcommand | Behavior |
| --- | --- |
| `add` | Adds or updates a module ref, or a group with `add group GROUP`. |
| `check` | Verifies the selected group against the lock file. Exits with code 1 on any failure. |
| `edit` | Edits group mappings with `edit group GROUP`, or the default group with `--default`. |
| `list` | Shows each module ref, or every group mapping with `--groups`. |
| `lock` | Resolves the configured refs into `foxy-project.lock`. |
| `remove` | Removes a module, one of its refs, or a group with `remove group GROUP`. |
| `sync` | Materializes the checkouts for the selected or named group. |

The commands write `foxy-project.toml`, `foxy-project.lock`, and the `.gitignore` lines for the checkout paths. The selected group lives in `.git/foxy-project/state.toml` and is never committed.

See the [modules reference](modules.md) for the configuration schema and the semantics of every subcommand.
