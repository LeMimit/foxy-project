# Add a module

Declare an external git repository as a module, lock its refs, and materialize its checkout. For a guided walkthrough, see [Vendor your first module](../tutorials/your-first-module.md). For every flag and failure mode, see the [modules reference](../reference/modules.md).

## 1. Add a ref

Run `foxy-project module add` with the module name, a ref name, and one pin.

```console
foxy-project module add NAME --name REFNAME --ref GITREF --url URL --path PATH
foxy-project module add NAME --name REFNAME --sha COMMIT --url URL --path PATH
```

`--url` and `--path` are required the first time you add the module. For an existing module they must match the declaration. `--url` accepts a git url or a local filesystem path. `--path` resolves relative to the project root.

Re-adding an existing ref name updates its pin in place.

The first `add` writes the declaration, creates a `default` group holding the new module, and sets `default-group`. Each later `add` of a new ref moves the `default` group to that ref.

Pass `--pyproject` to write `[tool.foxy-project.modules.NAME]` in `pyproject.toml` instead of `[modules.NAME]` in `foxy-project.toml`.

`add` never syncs. It writes the configuration, resolves the lock entry, and stops. On any failure, the configuration file and `foxy-project.lock` are restored byte for byte.

## 2. Lock the refs

Resolve the configured refs into `foxy-project.lock`.

```console
foxy-project module lock            # every ref of every module
foxy-project module lock NAME       # every ref of one module
```

Ref pins resolve through `git ls-remote` to the ref tip. Annotated tags peel to their commit. Sha pins are copied as-is.

## 3. Materialize the checkout

Create the checkout at the locked sha.

```console
foxy-project module sync            # the selected group, or default-group
foxy-project module sync GROUP      # the named group, and selects it
```

`sync` fetches and checks out the locked sha of the ref the group selects. It refuses a dirty checkout and errors on a missing lock entry. It appends the module path to `.gitignore`.

## 4. Verify

Confirm the checkout exists, its HEAD equals the locked sha, and git does not track the path.

```console
foxy-project module check
```

The command exits with code 0 when every checkout of the selected group aligns. Dirty working trees are warnings only.
