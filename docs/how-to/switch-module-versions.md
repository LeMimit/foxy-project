# Switch module versions

A group names one ref per module. Switching a group moves every checkout of the project between versions with one command.

## 1. Create a group

```console
foxy-project module add group GROUP --module NAME=REF [--module NAME=REF ...]
```

The group mapping must name every declared module exactly once. The command creates the group or replaces an existing one.

## 2. Update a group

Change only the named modules and keep the rest.

```console
foxy-project module edit group GROUP --module NAME=REF [--module NAME=REF ...]
```

The result must still cover every module. Otherwise the command fails and writes nothing.

Add `--default` to make GROUP the default group as well; on its own, `edit group GROUP --default` switches the default group without editing the mapping.

## 3. Sync the group

Materialize the checkouts and select the group.

```console
foxy-project module sync GROUP
```

Group switching runs offline when both locked shas are already cached. `sync` never re-resolves refs.

## 4. Verify the selection

```console
foxy-project module list --groups
foxy-project module check
```

`list --groups` prints every group's mapping and marks the selected group. `check` verifies the selected selection against the lock file and exits with code 0 when every checkout aligns.

## Switch back

A bare `foxy-project module sync` re-materializes the selected group. Sync another group to switch to it.

To change the active group without materializing anything, run `foxy-project module use GROUP`. A bare `check` then verifies that group, and a bare `sync` moves the checkouts to it.
