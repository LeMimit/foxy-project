# Version schemes

foxy-project computes the version from the git tags and the conventional commit types, with [setuptools-scm](https://github.com/pypa/setuptools_scm) under the hood. At an exact tag, the version equals the tag.

The increment follows the conventional commit specification: a `feat` commit adds a feature and a `fix` commit repairs a bug. Foxy-project bumps the minor version when the latest release holds a `feat` commit, and the patch version otherwise.

Three schemes control the version format.

| Scheme | Tag format | Dev suffix |
| --- | --- | --- |
| `pep440-conventional-commit-foxy` | `1.2.3` | `.devN` |
| `semver-conventional-commit-foxy` | `1.2.3` | `-devN` |
| `calendar-conventional-commit-foxy` | `2024.01.1` | `.devN` |

The default scheme is `semver-conventional-commit-foxy`. Set it with `version_scheme` in your [configuration](configuration.md).

## pep440-conventional-commit-foxy

Based on [PEP 440](https://peps.python.org/pep-0440/). The version holds major, minor, and patch numbers.

A `feat` commit increments the minor version and resets the patch. Every other type increments the patch. Foxy-project appends `.devN`, where N is the number of commits since the previous tag. `--next` drops the suffix and prints the release version.

## semver-conventional-commit-foxy

Based on [SemVer](https://semver.org/). The version holds major, minor, and patch numbers, like the PEP 440 scheme.

A `feat` commit increments the minor version and resets the patch. Every other type increments the patch. Foxy-project appends `-devN`, where N is the number of commits since the previous tag. `--next` drops the suffix.

## calendar-conventional-commit-foxy

Based on [CalVer](https://calver.org/). The version holds `YYYY.MM.P`, where MM is the zero-padded month and P is the patch number starting at 1 without zero padding.

A `feat` commit increments the month and resets the patch. Every other type increments the patch. The year increments after December. Foxy-project appends `.devN`, where N is the number of commits since the previous tag. `--next` drops the suffix.

## Limitations

- A breaking-change marker does not force a major bump. Every `feat` commit bumps the minor version.
- Pre-releases other than the `dev` suffix are not supported.

## Writing the version to a file

Set `version_file` to write the computed version to a file. Set `version_file_template` for a custom layout. Embedded templates exist for `.py` and `.txt` files. Other file types need a custom template. See the [configuration reference](configuration.md).
