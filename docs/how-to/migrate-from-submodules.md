# Migrate from git submodules

foxy-project has no migration command. Remove each submodule by hand, then declare it as a module.

## 1. Remove the submodule

Run the three git commands for each submodule path.

```console
git submodule deinit -f PATH
git rm PATH
```

Then clean up the leftover entries in `.gitmodules` and `.git/config`.

## 2. Declare the module

Add the repository as a module with the same path and a pinned ref.

```console
foxy-project module add NAME --name REFNAME --ref GITREF --url URL --path PATH
```

See [Add a module](add-a-module.md) for the flags.

## 3. Sync and verify

```console
foxy-project module sync
foxy-project module check
```

If a leftover submodule gitlink remains in the index, `check` reports the path as tracked and exits with code 1. Remove the gitlink, then run `check` again.
