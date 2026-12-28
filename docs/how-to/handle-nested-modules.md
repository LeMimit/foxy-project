# Handle nested modules

A module checkout can carry content of its own: git submodules, or a Foxy project that declares modules. `sync` materializes both and `check` verifies both. The `nested` flag of each ref pin opts a ref out. For every failure mode, see the [modules reference](../reference/modules.md).

## Sync the nested content

`sync` handles the nested content of every module whose selected ref sets `nested = true`:

- Git submodules are initialized and updated after the checkout lands on its locked sha.
- A Foxy project declared inside the checkout materializes its own modules, from its committed lock and its `default-group`.

A nested Foxy project must commit `foxy-project.lock` and set `default-group`. When either is missing, `sync` fails with the fix: run `foxy-project module lock` inside the nested checkout and commit the lock, or set `default-group` in the nested configuration. Refs are never re-resolved from the parent.

Nested checkouts cache under the same hierarchy as top-level ones, `cache/vendor/shared/vendor/deep.git`, and recurse in turn. A repeated nested checkout root fails with a cycle error.

A submodule with uncommitted changes refuses the sync: commit or stash the changes first, then sync again.

## Verify the nested state

```console
foxy-project module check          # verify the selection
foxy-project module check --sync   # repair what check finds
```

`check` fails when a submodule sits off the gitlink recorded in the checkout's commit, when a submodule is not initialized, or when a nested checkout is missing or drifted. `check --sync` repairs missing and drifted checkouts through the same recursion and never rewrites the lock.

## Opt a ref out

```console
foxy-project module add NAME --name REFNAME --ref REF --no-nested
```

`sync` and `check` skip the nested content of the checkout for that ref. Re-adding the ref without the flag keeps the stored value.

## Remove a module with nested content

```console
foxy-project module remove NAME --delete-checkout --force
```

The flag deletes the checkout directory, the cache at the module path key, every nested cache under that path, and the `.gitignore` line. The nested checkouts read as untracked content, so git reports the checkout as dirty and the command refuses without `--force`. Recreating the checkouts later needs the network: the caches are gone.
