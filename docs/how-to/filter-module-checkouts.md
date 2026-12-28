# Filter module checkouts

A module checkout can hold more than your project needs. The `filter` table of a ref pin lands only part of the repository in the worktree: `include` keeps the paths you list, and `exclude` keeps everything except them. A common case is a library's documentation without its full source tree. The bare cache stays full; only the worktree shrinks. For every failure mode, see the [modules reference](../reference/modules.md).

## Keep the paths you list

Set the filter when you add the ref, then sync:

```console
foxy-project module add NAME --name REFNAME --ref REF --url URL --path PATH --filter-include docs --filter-include README.md
foxy-project module sync
```

`sync` applies the filter with git sparse-checkout after the checkout lands on its locked sha. Only `docs/` and `README.md` land on disk. Sync verifies every entry in the commit tree first; a missing entry fails with an error naming the entry and leaves the previous patterns in place.

## Leave out the paths you do not want

`exclude` inverts the rule: everything lands except the listed entries.

```console
foxy-project module add NAME --name REFNAME --ref REF --url URL --path PATH --filter-exclude tests
foxy-project module sync
```

Re-adding the ref with a direction flag replaces the stored filter. Re-adding without a flag keeps it.

## The filter selects nested content

A ref with `nested = true` syncs only the nested items the filter selects:

- Git submodules whose paths match initialize; the rest stay uninitialized.
- Nested Foxy project modules whose paths match materialize; the rest stay absent.

`check` verifies the same selection: an excluded submodule that stays uninitialized, or a nested checkout that stays absent, is not a failure.

## Clear a filter

```console
foxy-project module add NAME --name REFNAME --ref REF --no-filter
foxy-project module sync
```

`--no-filter` clears the filter table. The next sync runs `git sparse-checkout disable` and restores the full checkout. `check` fails on a worktree whose sparse state no longer matches the configuration, and `check --sync` repairs it the same way.

## Show every filter

```console
foxy-project module list --filters
```

One line per filtered ref, with the direction and the entries: `shared.v1: include docs, README.md`. The flag prints `no filters configured` when no ref carries a filter, and composes with `--groups`.
