# How modules work

Modules are external git repositories that foxy-project checks out into the project tree. This page explains the design: why it replaces git submodules, how the worktree and cache layout works, and what the constraints are.

## The problem with submodules

A git submodule pins one ref per repository. Switching the whole project between two versions of a dependency means editing the submodule pointers and checking out each submodule by hand. The gitlink in the index ties the checkout path to the repository, and tooling treats the submodule directory as opaque.

Modules keep the checkout path stable and move the version choice into a group. One command switches every checkout of the project.

## The design

### Named refs and groups

Each module declares named refs in the configuration. A ref holds one pin: a git ref or a commit sha. A group names one ref per module. The configuration holds the names, and the lock file holds the resolved shas. This split lets a group switch run without touching the network when the shas are already local.

### Worktrees over a bare cache

Each module gets one bare repository cache under `.git/foxy-project/cache/`. Every checkout is a git worktree of that cache. Worktrees share one object database, so adding a second ref of the same module costs little, and switching a group reuses the objects already fetched.

### Partial checkouts

A ref pin can carry a `filter` table: `include` lists the paths the worktree keeps, `exclude` lists the paths it leaves out. `sync` applies the filter with git sparse-checkout in no-cone mode, so a library's docs can land without its source tree. The cache stays a full bare repository and only the worktree shrinks. The filter also selects nested content: only the submodules and nested modules the worktree keeps sync. `check` verifies that the applied patterns match the configuration, and `list --filters` shows every filter.

### The lock file

`foxy-project.lock` resolves every ref pin to a commit sha and is committed with the project. `lock` re-resolves the names through `git ls-remote`. `sync` never re-resolves. It checks out the locked sha. Two projects on the same commit of a module therefore agree byte for byte.

### Checkouts stay out of the index

Module paths are appended to `.gitignore` when `sync` materializes them. `check` verifies that git does not track the path, which catches leftover submodule gitlinks after a migration.

### Nested content

A module checkout can carry git submodules or declare a Foxy project of its own. `sync` materializes both: submodules update after the checkout lands, and a nested project syncs from its committed lock and default group, never resolving refs from the parent. The recursion tracks the chain of nested checkout roots and fails on a repeated root. Each ref pin carries a `nested` flag, default true, that opts a ref out. The parent lock stays flat: nested shas live in the nested project's own lock, committed with the module repo.

## Alternatives considered

- **Git submodules.** Rejected for the reasons above: one ref per submodule, hand-driven switching, and index coupling.
- **Plain copies without git.** Rejected because they lose history and make updates a manual diff.

## Constraints

- `sync` refuses a dirty checkout. Commit or stash your work before switching.
- A module path must not be tracked by the parent repository.
- The selected group lives in `.git/foxy-project/state.toml`, so the selection is per repository, not committed.
