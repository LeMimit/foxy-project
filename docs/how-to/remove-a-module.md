# Remove a module

Drop one ref, a whole module, its checkout, or a group. Every command prints what it removed.

## Remove one ref

```console
foxy-project module remove NAME --name REFNAME
```

The command deletes the ref and its lock entries. It refuses while any group still names the ref. Pass `--force` to rewrite those groups and drop the ref. It refuses the module's last ref and tells you to run `remove NAME` instead.

## Remove the whole module

```console
foxy-project module remove NAME
```

The command drops the module from every group and removes all its lock entries. The checkout stays on disk.

## Remove the checkout too

```console
foxy-project module remove NAME --delete-checkout
```

The command removes the checkout directory, the module's bare cache under `.git/foxy-project/cache/`, and its `.gitignore` line. It refuses a dirty checkout. Pass `--force` to delete a dirty checkout as well.

## Remove a group

```console
foxy-project module remove group GROUP
```

Removing the default group transfers `default-group` to another group, or clears it when no group remains.

## Check the result

```console
foxy-project module list
foxy-project module check
```

`list` should no longer show the module or the group. `check` exits with code 0 when the selected group aligns.
