# Configuration

foxy-project reads its configuration from the command line, from `foxy-project.toml`, and from `pyproject.toml`. Command line options override `foxy-project.toml`, which overrides `pyproject.toml`.

Foxy-project looks up `foxy-project.toml` and `pyproject.toml` in the repository root, then in each parent directory. Pass `--config PATH` to read a specific file instead.

Python projects configure through `[tool.foxy-project.changelog]` and `[tool.foxy-project.version]` in `pyproject.toml`. Other projects use the same sections without the tool prefix in `foxy-project.toml`.

## Changelog options

These options control `foxy-project changelog`.

| Option | Default | Meaning |
| --- | --- | --- |
| `gitlab` | `false` | Use the GitLab link pattern. |
| `github` | `true` | Use the GitHub link pattern. |
| `title` | `Changelog` | The changelog title. In `pyproject.toml` it defaults to the project name. |
| `description` | none | A description under the title. In `pyproject.toml` it defaults to the project description. |
| `output` | `CHANGELOG.md` | The file the changelog is written to. |
| `remote` | `origin` | The git remote used to build compare links. |
| `latest_version` | none | Treat this version as the latest release. |
| `unreleased` | `false` | Include a section for changes after the last tag. |
| `template` | `compact` | A template name (`compact` or `lastrelease`) or a path to a custom Jinja2 template. |
| `diff_url` | none | Override the compare url. Use `{current}` and `{previous}` for the tags. |
| `issue_url` | none | Override the issue url. Use `{id}` for the issue id. |
| `issue_pattern` | `(#([\w-]+))` | The regex that finds issue ids in commit messages. It holds two groups: the original match and the id. |
| `tag_pattern` | `semver` | The version tag pattern: `semver`, `calendar`, or a custom regex with one group named `version`. |
| `tag_prefix` | `""` | The prefix of version tags, such as `v`. |
| `stdout` | `false` | Print the changelog instead of writing it to `output`. |
| `starting_commit` | `""` | The first commit to include. |
| `stopping_commit` | `HEAD` | The last commit to include. |

## Variant emojis

Configure an emoji per variant to display before the variant name in the changelog.

```toml
[tool.foxy-project.changelog.variants]
api = "📡"
cli = "🖥️"
ui = "🎨"
```

A variant without a configured emoji displays without one.

## Version options

These options control `foxy-project version`. See [Version schemes](version-schemes.md) for how the scheme computes a version.

| Option | Default | Meaning |
| --- | --- | --- |
| `version_scheme` | `semver-conventional-commit-foxy` | How the version is computed. See [Version schemes](version-schemes.md). |
| `local_scheme` | `node-and-date` | The setuptools-scm local scheme appended to the version. |
| `version_file` | none | A file written with the current version. Generation is off unless you set it. |
| `version_file_template` | none | A format string for the version file. Embedded templates exist for `.py` and `.txt`. |
| `relative_to` | `.` | A file or directory from which the repository root is resolved. |
| `tag_regex` | semver regex | A Python regex that extracts the version from any SCM tag. It needs one match group, or a group named `version`. |
| `parentdir_prefix_version` | none | Strip this prefix from the parent directory name when detection fails. |
| `fallback_version` | none | The version to use when no detection method works. |

## Modules options

The modules section lives in a single file: `[modules]`, `[groups]`, and `default-group` in `foxy-project.toml`, or their `[tool.foxy-project]` counterparts in `pyproject.toml`. Declaring the section in both files is an error, and nothing merges across files.

See the [modules reference](modules.md) for the full schema and the command semantics.

## Examples

```toml
# foxy-project.toml
[changelog]
tag_pattern = "semver"

[version]
local_scheme = "no-local-version"
```

```toml
# pyproject.toml
[tool.foxy-project.changelog]
tag_pattern = "semver"

[tool.foxy-project.version]
version_scheme = "semver-conventional-commit-foxy"
```
