# Add your first module

In this tutorial you add an external git repository to your project with foxy-project module. You will add a module with two refs, put the refs in groups, sync the checkouts, switch between the groups, and remove the module. Each command prints what it did.

You need foxy-project installed and a git repository to work in.

## 1. Create a repository to add

Create a small repository with two versions to add.

```console
git init demo-lib
cd demo-lib
git commit --allow-empty -m "feat: add the greeting"
git tag v1.0.0
git commit --allow-empty -m "fix: correct the sender"
git tag v1.1.0
cd ..
```

## 2. Add the module and its refs

In your project repository, declare the module and one ref for each version. The `--url` value can be a git url or a local path.

```console
foxy-project module add demo --name stable --ref v1.0.0 --url ../demo-lib --path modules/demo
foxy-project module add demo --name edge --ref v1.1.0 --url ../demo-lib --path modules/demo
```

The first `add` writes `foxy-project.toml`, locks the ref, and creates a `default` group holding `demo = stable`. Each later `add` of a new ref moves the `default` group to that ref.

```text
added module demo to foxy-project.toml
created group 'default' with demo = stable
set default-group = 'default'
locked demo.stable at 95898538f09ebd620a76ff7e7ba59dbe902b16c4
updated ref demo.edge in foxy-project.toml
group 'default' now pins demo to 'edge'
locked demo.edge at a93e4dfd5faee4d287600c6b16bba53d72f65fb8
```

## 3. Put the refs in a group

Create a `release` group that pins `demo` to the stable ref. A group must name every declared module exactly once.

```console
foxy-project module add group release --module demo=stable
```

```text
added group 'release' with demo = stable
```

## 4. Sync the checkouts

`sync` materializes the checkouts of a group from the lock file. A bare `sync` uses the selected group. The first run has no selection, so it uses `default-group`, which now pins `demo` to `edge`.

```console
foxy-project module sync
```

```text
synced demo (edge)
sync done: 1 synced, 0 failed, 0.4s total
  demo  ok  0.4s
```

Naming a group syncs it and records it as the selected group.

```console
foxy-project module sync release
```

```text
synced demo (stable)
sync done: 1 synced, 0 failed, 0.3s total
  demo  ok  0.3s
```

## 5. Inspect and verify

`list` prints one row per ref. The star marks the ref the selected group uses.

```console
foxy-project module list
```

```text
name  ref      pin         path          status
demo  *stable  ref v1.0.0  modules/demo  locked
demo  edge     ref v1.1.0  modules/demo  locked
selected group: release
```

`check` verifies the selected selection against the lock file. It exits with code 0 when every checkout aligns.

```console
foxy-project module check
```

```text
group 'release': all 1 checkout(s) aligned
```

## 6. Switch between groups

Sync another group to switch the whole set of checkouts. The group becomes the selected one.

```console
foxy-project module sync default
```

```text
synced demo (edge)
sync done: 1 synced, 0 failed, 0.3s total
  demo  ok  0.3s
```

`list` now marks the `default` selection.

```text
name  ref     pin         path          status
demo  stable  ref v1.0.0  modules/demo  locked
demo  *edge   ref v1.1.0  modules/demo  locked
selected group: default
```

## 7. Remove the module

Remove the module from the configuration, every group, and the lock file.

```console
foxy-project module remove demo
```

```text
removed demo from foxy-project.toml
removed demo from groups default, release
removed demo from foxy-project.lock
checkout kept at modules/demo; re-run with --delete-checkout to remove it
```

The checkout stays on disk. Re-run with `--delete-checkout` to remove the checkout directory, the module cache, and the `.gitignore` line.

## Next steps

- [Add a module](../how-to/add-a-module.md) and [Remove a module](../how-to/remove-a-module.md) cover every flag and failure mode.
- [Switch module versions](../how-to/switch-module-versions.md) covers groups in depth.
- [How modules work](../explanation/how-modules-work.md) explains the worktree and cache design.
