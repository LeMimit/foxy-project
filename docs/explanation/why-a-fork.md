# Why this fork exists

[Foxy project](https://github.com/LeMimit/foxy-project) is a fork of [auto-changelog](https://github.com/KeNaCo/auto-changelog), written by Ken Mijime. Upstream stopped being maintained. The maintainer of this fork needed changes for personal use and published them for everyone.

## What the fork added

Auto-changelog generates a changelog from the git history. The fork grew three areas on top of that base:

- **Version management.** Three conventional-commit version schemes built on setuptools-scm, plus version-file generation. See [Version schemes](../reference/version-schemes.md).
- **Modules.** External git repositories checked out into the project tree with named refs, groups, and a lock file, as an alternative to git submodules. See [How modules work](how-modules-work.md).
- **Commit validation.** The `check` command validates one commit message against the changelog parser. See [Validate a commit message](../how-to/validate-commit-messages.md).

The variant emojis and the calendar tag pattern extend the changelog generator itself.

## Maintenance model

The fork serves the maintainer's personal use first. Expectations for everyone else:

- Feature requests and bug fixes get best-effort attention. There is no response time commitment.
- The [contributing guide](../../CONTRIBUTING.md) does not accept modifications from other users for now.
- Not every code path carries a test.

The [changelog](../../CHANGELOG.md) records what changed in each release.
