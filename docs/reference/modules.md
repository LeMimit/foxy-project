# Modules reference

Modules vendor external git repositories into your project tree as an alternative to git submodules. For the design rationale, see [How modules work](../explanation/how-modules-work.md). For task guides, see the [how-to guides](../../README.md#how-to-guides).

## Configuration

The modules section lives in a single file. Declare it in `[modules]`, `[groups]`, and `default-group` at the root of `foxy-project.toml`, or in `[tool.foxy-project.modules]`, `[tool.foxy-project.groups]`, and `[tool.foxy-project.default-group]` in `pyproject.toml`. Declaring it in both files is an error, and nothing merges across files.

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

### Modules

Each module declares a `url`, a `path`, and a `refs` table.

- `url` is a git repository url or a local filesystem path.
- `path` is the checkout location, resolved relative to the project root. Absolute paths are kept as-is.
- `refs` maps a ref name to exactly one pin: `{ ref = "..." }` for a git ref or `{ sha = "..." }` for a commit sha. Ref names are unique within a module.
- Each pin takes an optional `nested` boolean, default `true`. When `false`, `sync` and `check` skip the nested content of the checkout for that ref: git submodules and a Foxy project declared inside the checkout. Any other value is a configuration error.

### Groups

Each group maps every declared module to one ref name.

- Every group names every module exactly once. Unknown module or ref names are errors.
- Group names are unique. Ref names and group names live in separate namespaces, so the same name can be both.
- `default-group` names an existing group in the same file.

The configuration is validated on every read. `list`, `lock`, `sync`, and `check` all fail on an invalid configuration with an actionable message.

## Generated files

- `foxy-project.lock` at the project root, committed. It holds the resolved sha of every ref pin. `lock` rewrites it from the configuration.
- `.git/foxy-project/state.toml` holds the selected group under `[modules] group`. It is never committed.
- `.git/foxy-project/cache/` holds one bare repository cache per module, keyed by the checkout path relative to the project root: `cache/vendor/shared.git`. The checkouts of a nested Foxy project cache under the same hierarchy: `cache/vendor/shared/vendor/deep.git`. A module path outside the project root keys on a flattened full path. `sync` migrates a cache stored under the old name-keyed layout (`cache/<name>.git`) to the path key. Checkouts are git worktrees of these caches.
- `.gitignore` gains a line for each module path when `sync` materializes a checkout.

## Commands

Every parameter is a flag or argument. The commands never prompt.

### add

```console
foxy-project module add NAME --name REFNAME (--ref REF | --sha SHA) [--url URL] [--path PATH] [--pyproject] [--nested | --no-nested]
foxy-project module add group GROUP --module NAME=REF [--module NAME=REF ...]
```

The ref form declares or updates a module ref:

- `--url` and `--path` are required only when the module does not exist yet. For an existing module they must match the declaration.
- Re-adding an existing ref name updates its pin in place.
- `--nested` and `--no-nested` set the `nested` flag of the pin. A new ref defaults to `true`. Re-adding an existing ref without a flag keeps the stored value. A flag overrides it when given.
- `add` never syncs. It writes the configuration, resolves the lock entry, and stops. On any failure, the configuration file and `foxy-project.lock` are restored byte for byte.
- The module joins every existing group with the new ref, and the command prints every group touched. The first `add` creates a `default` group holding the new module and sets `default-group = "default"`.

The group form creates or replaces a group mapping. The mapping must name every declared module.

`--pyproject` writes `[tool.foxy-project.modules.NAME]` in `pyproject.toml` instead of `[modules.NAME]` in `foxy-project.toml`.

### edit

```console
foxy-project module edit group GROUP [--module NAME=REF ...] [--default]
```

Updates only the named modules and keeps the rest. The result must still cover every module, or the command fails and writes nothing. At least one of `--module` or `--default` is required.

`--default` sets `default-group` to GROUP. On its own, it switches the default group without editing the mapping; combined with `--module`, it edits the mapping and sets the default in one run.

### remove

```console
foxy-project module remove NAME [--name REF] [--delete-checkout] [--force]
foxy-project module remove group GROUP
```

- `remove NAME --name REF` deletes one ref and its lock entries. It refuses while any group still names the ref, unless `--force` rewrites the groups to drop it. It refuses the module's last ref and points to `remove NAME`.
- `remove NAME` deletes the whole module: it drops the module from every group and removes all its lock entries. The checkout stays unless `--delete-checkout` removes the checkout directory, the cache at the module path key, every nested cache under that path, and the `.gitignore` line. That flag refuses a dirty checkout unless `--force` is given.
- `remove group GROUP` deletes one group. Removing the default group transfers `default-group` to another group or clears it when no group remains.

### lock

```console
foxy-project module lock [NAME]
```

Resolves the configured refs into `foxy-project.lock`. Ref pins resolve through `git ls-remote` to the ref tip, peeling annotated tags. Sha pins are copied as-is. Without `NAME`, every ref of every module is rewritten. With `NAME`, every ref of that module is resolved and the rest of the lock is kept.

### sync

```console
foxy-project module sync [GROUP]
```

Materializes the group's checkouts from the lock, in place: fetch and checkout at the locked sha of the ref the group selects, refusing a dirty checkout. It never re-resolves refs, errors on a missing lock entry, and appends each module path to `.gitignore`.

A bare `sync` uses the selected group from the local state when present, else `default-group`. `sync GROUP` records GROUP in the local state first, then materializes.

For a ref whose `nested` flag is set, `sync` also handles the nested content of the checkout:

- **Git submodules.** After the checkout lands on the locked sha, `sync` runs `git submodule update --init --recursive`. It refuses when a submodule has uncommitted changes, and the error names the path. Committed-only divergence inside a submodule is left to git, which detaches the submodule onto the recorded pointer.
- **Nested Foxy projects.** When the checkout declares a modules section, `sync` materializes its modules from the nested project's committed `foxy-project.lock` and its `default-group`. The nested checkout must commit the lock and set a default group; when either is missing, the sync fails with an error naming the nested checkout root and the fix. Refs are never re-resolved. Nested checkouts materialize through the same cache-first worktree mechanism, keyed under the project root, and carry their own nested content in turn. A repeated nested checkout root is a cycle error naming the cycle. A nested module path that escapes the nested checkout root is a configuration error.

`.gitignore` entries stay top-level only: nested paths sit inside an already ignored directory. A failure inside nested content folds into the module's error entry; the remaining modules still sync, and the command exits with code 1.

### check

```console
foxy-project module check [--sync]
```

Verifies the selected group only: for each module, the checkout exists, HEAD equals the locked sha of the ref the selection uses, and the path is not tracked by the parent git repository. Unused refs are not checked. Any failure exits with code 1.

For a ref whose `nested` flag is set, `check` verifies the nested content too. Every submodule of the checkout must be initialized and sit on the gitlink recorded in the checkout's commit; an uninitialized or drifted submodule is a failure. Every checkout of a nested Foxy project must exist at the sha its committed lock pins for the ref the nested default group selects. The dirty working-tree warning covers the tracked files of the checkout, not submodule state: a submodule off its gitlink is the failure above, and uncommitted work inside a submodule surfaces when `sync` refuses it.

`--sync` materializes missing and drifted checkouts through the same recursion, submodules and nested checkouts included, and never rewrites the lock.

### list

```console
foxy-project module list [--groups]
```

Prints one row per module ref: name, ref name, pin, path, and status (`locked` or `unlocked`). The ref the selected group uses is marked with `*`, and the selected group is named below the table.

`--groups` prints every group's module-to-ref mapping and marks the selected group.
