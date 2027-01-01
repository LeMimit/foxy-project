# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""The ``foxy-project module`` command group."""

from __future__ import annotations

import re

from pathlib import Path
from typing import TYPE_CHECKING
from typing import NoReturn

import click

from foxy_project.config.pyproject_reading import PYPROJECT
from foxy_project.modules import config_writing
from foxy_project.modules import state
from foxy_project.modules.config import Module
from foxy_project.modules.config import ModuleConfigError
from foxy_project.modules.config import ModulesConfig
from foxy_project.modules.config import Ref
from foxy_project.modules.config import RefFilter
from foxy_project.modules.config import read_modules
from foxy_project.modules.lock import LOCK_FILE
from foxy_project.modules.lock import Lock
from foxy_project.modules.lock import read_lock
from foxy_project.modules.lock import write_lock
from foxy_project.modules.progress import SyncDisplay
from foxy_project.modules.workspace import WorkspaceError
from foxy_project.modules.workspace import apply_ref_filter
from foxy_project.modules.workspace import cache_path
from foxy_project.modules.workspace import ensure_ignored
from foxy_project.modules.workspace import has_nested_project
from foxy_project.modules.workspace import has_submodules
from foxy_project.modules.workspace import has_tracked_changes
from foxy_project.modules.workspace import head_sha
from foxy_project.modules.workspace import is_dirty
from foxy_project.modules.workspace import is_tracked
from foxy_project.modules.workspace import materialize_checkout
from foxy_project.modules.workspace import migrate_cache
from foxy_project.modules.workspace import remove_ignored
from foxy_project.modules.workspace import remove_tree
from foxy_project.modules.workspace import resolve_ref
from foxy_project.modules.workspace import sync_nested
from foxy_project.modules.workspace import sync_submodules
from foxy_project.modules.workspace import verify_filter
from foxy_project.modules.workspace import verify_nested
from foxy_project.modules.workspace import verify_submodules


if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence


def _remove_tree(path: Path) -> None:
    """Delete the directory tree at ``path``; a workspace error becomes a CLI error."""
    try:
        remove_tree(path)
    except WorkspaceError as error:
        raise click.ClickException(str(error)) from error


def _project_root() -> Path:
    return Path.cwd()


def _load_config() -> ModulesConfig:
    try:
        return read_modules(_project_root())
    except ModuleConfigError as error:
        raise click.ClickException(str(error)) from error


def _require_modules_file(root: Path) -> tuple[Path, bool]:
    """The file declaring the modules section, and whether it uses the tool name."""
    path = config_writing.find_modules_file(root)
    if path is None:
        raise click.ClickException(
            "no modules section in pyproject.toml or foxy-project.toml;"
            " run foxy-project module add first"
        )
    return path, path.name == PYPROJECT


def _add_use_tool_name(root: Path, *, pyproject: bool) -> bool:
    """
    Whether the modules section belongs in pyproject.toml, in one file.

    A section that already exists is updated in place; --pyproject only
    picks the file for a project without a modules section yet.
    """
    existing = config_writing.find_modules_file(root)
    if existing is None:
        return pyproject
    if pyproject and existing.name != PYPROJECT:
        raise click.ClickException(
            f"the modules section lives in {existing.name}; --pyproject would"
            f" split it across files, so re-run without --pyproject to update"
            f" {existing.name} in place"
        )
    return existing.name == PYPROJECT


def _display_path(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _valid_groups_hint(config: ModulesConfig) -> str:
    return ", ".join(sorted(config.groups)) or "none"


_FILTER_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _filter_entries(entries: Sequence[str], flag: str) -> tuple[str, ...]:
    """The entries of one filter direction flag, normalized like the config
    parser and refusing the entries it refuses."""
    validated: list[str] = []
    for entry in entries:
        candidate = entry.removeprefix("./")
        candidate = candidate.rstrip("/")
        if (
            not candidate
            or candidate.startswith(("/", "\\"))
            or _FILTER_DRIVE_RE.match(candidate)
            or ".." in candidate.split("/")
        ):
            raise click.ClickException(
                f"{flag} requires a relative path without '..' segments, got {entry!r}"
            )
        validated.append(candidate)
    return tuple(validated)


def _parse_module_pairs(pairs: Sequence[str], action: str) -> dict[str, str]:
    """Parse repeatable ``--module NAME=REF`` pairs into one mapping."""
    mapping: dict[str, str] = {}
    for pair in pairs:
        module_name, separator, ref_name = pair.partition("=")
        if not separator or not module_name or not ref_name:
            raise click.ClickException(
                f"{action}: --module expects NAME=REF, got {pair!r}"
            )
        if module_name in mapping:
            raise click.ClickException(
                f"{action}: --module names module {module_name!r} twice"
            )
        mapping[module_name] = ref_name
    if not mapping:
        raise click.ClickException(
            f"{action}: at least one --module NAME=REF is required"
        )
    return mapping


def _check_group_mapping(
    config: ModulesConfig, mapping: Mapping[str, str], action: str
) -> None:
    """Every mapped module must exist and name one of its refs."""
    for module_name, ref_name in mapping.items():
        module = config.modules.get(module_name)
        if module is None:
            raise click.ClickException(
                f"{action}: unknown module {module_name!r} in the project configuration"
            )
        if ref_name not in module.refs:
            valid = ", ".join(sorted(module.refs))
            raise click.ClickException(
                f"{action}: module {module_name!r} has no ref {ref_name!r};"
                f" valid refs: {valid}"
            )


def _add_group(root: Path, group: str | None, module_pairs: Sequence[str]) -> None:
    """Create or replace one group mapping, covering every declared module."""
    if group is None:
        raise click.ClickException(
            "module add group requires a GROUP name:"
            " foxy-project module add group GROUP --module NAME=REF"
        )
    config = _load_config()
    mapping = _parse_module_pairs(module_pairs, "modules add group")
    _check_group_mapping(config, mapping, "modules add group")
    missing = sorted(set(config.modules) - set(mapping))
    if missing:
        raise click.ClickException(
            f"group {group!r} must name every module; missing {', '.join(missing)}"
        )
    _, use_tool_name = _require_modules_file(root)
    existed = group in config.groups
    config_writing.write_group(root, group, mapping, use_tool_name=use_tool_name)
    entries = ", ".join(f"{module} = {mapping[module]}" for module in sorted(mapping))
    verb = "replaced" if existed else "added"
    click.echo(f"{verb} group {group!r} with {entries}")


def _add_module(
    root: Path,
    name: str,
    group: str | None,
    ref_name: str | None,
    ref: str | None,
    sha: str | None,
    url: str | None,
    module_path: str | None,
    module_pairs: Sequence[str],
    pyproject: bool,
    nested: bool | None,
    filter_include: Sequence[str],
    filter_exclude: Sequence[str],
    no_filter: bool,
) -> None:
    """Add or update one module ref, then its lock entry and the group mappings."""
    if group is not None:
        raise click.ClickException(
            f"{group!r} is only used with 'modules add group GROUP --module NAME=REF'"
        )
    if module_pairs:
        raise click.ClickException(
            "--module is only used with 'modules add group GROUP'"
        )
    if not ref_name:
        raise click.ClickException(
            "add requires --name REFNAME, the name of the ref pin"
        )
    if (ref is None) == (sha is None):
        raise click.ClickException("exactly one of --ref or --sha is required")
    if filter_include and filter_exclude:
        raise click.ClickException(
            "give either --filter-include or --filter-exclude, not both in one run"
        )
    if no_filter and (filter_include or filter_exclude):
        raise click.ClickException(
            "--no-filter clears the filter; it cannot combine with"
            " --filter-include or --filter-exclude"
        )
    include = _filter_entries(filter_include, "--filter-include")
    exclude = _filter_entries(filter_exclude, "--filter-exclude")
    config = _load_config()
    module = config.modules.get(name)
    if module is None:
        if url is None or module_path is None:
            raise click.ClickException(
                f"--url and --path are required when adding module {name!r}"
            )
        target = root / Path(module_path)
        for other in config.modules.values():
            if other.name != name and other.path == target:
                raise click.ClickException(
                    f"path {module_path} is already used by module {other.name!r}"
                )
        declared_url = url
        declared_path = module_path
    else:
        if url is not None and url != module.url:
            raise click.ClickException(
                f"--url {url!r} does not match the url of module {name!r}"
                f" ({module.url}); fix the configuration first"
            )
        if module_path is not None and root / Path(module_path) != module.path:
            raise click.ClickException(
                f"--path {module_path!r} does not match the path of module"
                f" {name!r} ({_display_path(root, module.path)}); fix the"
                " configuration first"
            )
        declared_url = module.url
    use_tool_name = _add_use_tool_name(root, pyproject=pyproject)
    config_file = config_writing.config_path(root, use_tool_name=use_tool_name)
    lock_file = root / LOCK_FILE
    config_snapshot = config_writing.snapshot(config_file)
    lock_snapshot = config_writing.snapshot(lock_file)

    def fail(message: str) -> NoReturn:
        config_writing.restore(config_file, config_snapshot)
        config_writing.restore(lock_file, lock_snapshot)
        raise click.ClickException(message)

    pin = _resolve_pin(ref, sha, nested, include, exclude, no_filter, module, ref_name)
    try:
        if module is None:
            config_writing.write_entry(
                root,
                name,
                config_writing.ModuleEntry(
                    url=declared_url,
                    path=declared_path,
                    refs={ref_name: pin},
                ),
                use_tool_name=use_tool_name,
            )
            click.echo(f"added module {name} to {config_file.name}")
        else:
            config_writing.write_ref(
                root, name, ref_name, pin, use_tool_name=use_tool_name
            )
            click.echo(f"updated ref {name}.{ref_name} in {config_file.name}")
        if config.groups:
            _auto_add_to_groups(root, config, name, ref_name, use_tool_name)
        else:
            config_writing.write_group(
                root, "default", {name: ref_name}, use_tool_name=use_tool_name
            )
            config_writing.set_default_group(
                root, "default", use_tool_name=use_tool_name
            )
            click.echo(f"created group 'default' with {name} = {ref_name}")
            click.echo("set default-group = 'default'")
    except config_writing.ConfigWritingError as error:
        fail(str(error))
    if ref is not None:
        try:
            locked_sha = resolve_ref(declared_url, ref)
        except WorkspaceError as error:
            fail(
                f"{error}; check the ref name, fix the configuration, and re-run"
                " foxy-project module add"
            )
    else:
        assert sha is not None  # exactly one of --ref/--sha was checked above
        locked_sha = sha
    try:
        current = read_lock(root)
    except ModuleConfigError as error:
        fail(f"{error}; fix or remove {LOCK_FILE}, then re-run foxy-project module add")
    shas = dict(current.shas)
    shas[(name, ref_name)] = locked_sha
    write_lock(Lock(shas), root)
    click.echo(f"locked {name}.{ref_name} at {locked_sha}")


def _resolve_pin(
    ref: str | None,
    sha: str | None,
    nested: bool | None,
    filter_include: tuple[str, ...],
    filter_exclude: tuple[str, ...],
    no_filter: bool,
    module: Module | None,
    ref_name: str,
) -> Ref:
    """The pin of one ref: the given flag wins, else the stored value, else True.

    The filter follows the same rule: a direction flag replaces the stored
    filter, --no-filter clears it, and an omitted flag keeps the stored value.
    """
    if nested is None:
        if module is not None and ref_name in module.refs:
            nested = module.refs[ref_name].nested
        else:
            nested = True
    if no_filter:
        ref_filter: RefFilter | None = None
    elif filter_include:
        ref_filter = RefFilter(include=filter_include)
    elif filter_exclude:
        ref_filter = RefFilter(exclude=filter_exclude)
    elif module is not None and ref_name in module.refs:
        ref_filter = module.refs[ref_name].filter
    else:
        ref_filter = None
    if ref is not None:
        return Ref(ref=ref, nested=nested, filter=ref_filter)
    assert sha is not None  # exactly one of --ref/--sha was checked above
    return Ref(sha=sha, nested=nested, filter=ref_filter)


def _auto_add_to_groups(
    root: Path,
    config: ModulesConfig,
    name: str,
    ref_name: str,
    use_tool_name: bool,
) -> None:
    """Point every existing group at the new ref; print every group touched."""
    for group, mapping in sorted(config.groups.items()):
        if mapping.get(name) == ref_name:
            continue
        new_mapping = {**mapping, name: ref_name}
        config_writing.write_group(
            root, group, new_mapping, use_tool_name=use_tool_name
        )
        click.echo(f"group {group!r} now pins {name} to {ref_name!r}")


def _remove_group(
    root: Path, group: str | None, ref_name: str | None, delete_checkout: bool
) -> None:
    """Delete one group mapping, transferring or clearing default-group."""
    if group is None:
        raise click.ClickException(
            "module remove group requires a GROUP name:"
            " foxy-project module remove group GROUP"
        )
    if ref_name is not None or delete_checkout:
        raise click.ClickException(
            "--name and --delete-checkout are not used with 'module remove group GROUP'"
        )
    config = _load_config()
    if group not in config.groups:
        raise click.ClickException(
            f"no group {group!r} in the project configuration; valid groups:"
            f" {_valid_groups_hint(config)}"
        )
    _, use_tool_name = _require_modules_file(root)
    config_writing.remove_group(root, group, use_tool_name=use_tool_name)
    click.echo(f"removed group {group!r}")
    if config.default_group == group:
        remaining = sorted(name for name in config.groups if name != group)
        if remaining:
            config_writing.set_default_group(
                root, remaining[0], use_tool_name=use_tool_name
            )
            click.echo(f"default-group transferred to {remaining[0]!r}")
        else:
            config_writing.set_default_group(root, None, use_tool_name=use_tool_name)
            click.echo("cleared default-group")


def _remove_ref(
    root: Path,
    config: ModulesConfig,
    module: Module,
    ref_name: str,
    delete_checkout: bool,
    force: bool,
    use_tool_name: bool,
) -> None:
    """Delete one ref of a module and its lock entries, rewriting groups on --force."""
    name = module.name
    if ref_name not in module.refs:
        raise click.ClickException(
            f"module {name!r} has no ref {ref_name!r}; valid refs:"
            f" {', '.join(sorted(module.refs))}"
        )
    if len(module.refs) == 1:
        raise click.ClickException(
            f"{ref_name!r} is the last ref of module {name!r}; run foxy-project"
            f" module remove {name} to remove the whole module"
        )
    if delete_checkout:
        raise click.ClickException(
            "--delete-checkout removes a whole module checkout; it does not"
            " apply to a single ref"
        )
    naming = sorted(
        group
        for group, mapping in config.groups.items()
        if mapping.get(name) == ref_name
    )
    replacement = min(ref for ref in module.refs if ref != ref_name)
    if naming and not force:
        raise click.ClickException(
            f"groups {', '.join(naming)} still name {name}.{ref_name}; re-run"
            f" with --force to rewrite them to {replacement!r}"
        )
    config_file = config_writing.config_path(root, use_tool_name=use_tool_name)
    lock_present = (root / LOCK_FILE).exists()
    current_lock = None
    if lock_present:
        try:
            current_lock = read_lock(root)
        except ModuleConfigError as error:
            raise click.ClickException(
                f"{error}; fix or remove {LOCK_FILE}, then re-run foxy-project"
                " module remove"
            ) from error
    try:
        config_writing.remove_ref(root, name, ref_name, use_tool_name=use_tool_name)
        if force:
            for group in naming:
                new_mapping = {**config.groups[group], name: replacement}
                config_writing.write_group(
                    root, group, new_mapping, use_tool_name=use_tool_name
                )
                click.echo(
                    f"group {group!r}: {name} rewritten from {ref_name!r}"
                    f" to {replacement!r}"
                )
    except config_writing.ConfigWritingError as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"removed ref {name}.{ref_name} from {config_file.name}")
    if current_lock is not None:
        shas = {
            key: sha
            for key, sha in current_lock.shas.items()
            if key != (name, ref_name)
        }
        write_lock(Lock(shas), root)
        click.echo(f"removed {name}.{ref_name} from {LOCK_FILE}")


def _remove_module(
    root: Path,
    config: ModulesConfig,
    module: Module,
    delete_checkout: bool,
    force: bool,
    use_tool_name: bool,
) -> None:
    """Delete a whole module: config entry, group mappings, lock entries, and
    with --delete-checkout the checkout and the module's bare cache."""
    name = module.name
    checkout = module.path
    config_file = config_writing.config_path(root, use_tool_name=use_tool_name)
    lock_present = (root / LOCK_FILE).exists()
    current_lock = None
    if lock_present:
        try:
            current_lock = read_lock(root)
        except ModuleConfigError as error:
            raise click.ClickException(
                f"{error}; fix or remove {LOCK_FILE}, then re-run foxy-project"
                " module remove"
            ) from error
    if delete_checkout and checkout.exists():
        try:
            dirty = is_dirty(checkout)
        except WorkspaceError:
            dirty = False  # not a git checkout: nothing to protect
        if dirty and not force:
            if has_tracked_changes(checkout):
                raise click.ClickException(
                    f"refusing to delete the dirty checkout {checkout};"
                    " commit or stash the changes, or re-run with --force"
                )
            raise click.ClickException(
                f"refusing to delete the dirty checkout {checkout}; it holds"
                " untracked content or uncommitted work in a submodule."
                " Re-run with --force to delete it anyway."
            )
    try:
        config_writing.remove_module(root, name, use_tool_name=use_tool_name)
    except config_writing.ConfigWritingError as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"removed {name} from {config_file.name}")
    naming = sorted(
        group for group, mapping in config.groups.items() if name in mapping
    )
    if naming:
        click.echo(f"removed {name} from groups {', '.join(naming)}")
    if current_lock is not None:
        shas = {key: sha for key, sha in current_lock.shas.items() if key[0] != name}
        write_lock(Lock(shas), root)
        click.echo(f"removed {name} from {LOCK_FILE}")
    if delete_checkout:
        if checkout.exists():
            _remove_tree(checkout)
            click.echo(f"deleted checkout {_display_path(root, checkout)}")
        cache = cache_path(root, checkout)
        if cache.exists():
            _remove_tree(cache)
            click.echo(f"deleted cache {_display_path(root, cache)}")
        # the path prefix holds every nested cache key, e.g.
        # cache/modules/shared.git and cache/modules/shared/modules/deep.git
        prefix = cache.with_name(cache.name.removesuffix(".git"))
        if prefix.is_dir():
            _remove_tree(prefix)
            click.echo(f"deleted nested caches under {_display_path(root, prefix)}")
        try:
            remove_ignored(root, checkout)
        except WorkspaceError as error:
            click.echo(f"warning: {error}", err=True)
    elif checkout.exists():
        click.echo(
            f"checkout kept at {_display_path(root, checkout)};"
            " re-run with --delete-checkout to remove it"
        )


@click.group(help="Manage git-based modules declared in the project configuration.")
def module() -> None:
    pass


@module.command(
    name="add",
    help="Add or update a module ref, or a group with 'add group GROUP'.",
)
@click.argument("name")
@click.argument("group", required=False)
@click.option("--name", "ref_name", help="Name of the ref pin to add or update.")
@click.option("--ref", help="Git ref to lock; resolved through git ls-remote.")
@click.option("--sha", help="Commit sha to lock; copied as-is.")
@click.option("--url", help="Git repository url of the module.")
@click.option(
    "--path", "module_path", help="Checkout path, relative to the project root."
)
@click.option(
    "--module",
    "module_pairs",
    multiple=True,
    metavar="NAME=REF",
    help="One module-to-ref entry of the group; repeatable."
    " Only used with 'add group GROUP'.",
)
@click.option(
    "--pyproject",
    is_flag=True,
    default=False,
    help="Write [tool.foxy-project.modules.NAME] in pyproject.toml instead of"
    " [modules.NAME] in foxy-project.toml.",
)
@click.option(
    "--nested/--no-nested",
    "nested",
    default=None,
    help="Set the nested flag of the ref pin: whether sync handles git"
    " submodules and a nested Foxy project inside the checkout. A new ref"
    " defaults to true; re-adding without the flag keeps the stored value.",
)
@click.option(
    "--filter-include",
    multiple=True,
    metavar="PATH",
    help="One path the checkout keeps; repeatable. Sets the include filter"
    " of the ref, replacing any stored filter. Errors with --filter-exclude.",
)
@click.option(
    "--filter-exclude",
    multiple=True,
    metavar="PATH",
    help="One path the checkout leaves out; repeatable. Sets the exclude"
    " filter of the ref, replacing any stored filter. Errors with"
    " --filter-include.",
)
@click.option(
    "--no-filter",
    is_flag=True,
    default=False,
    help="Clear the filter table of the ref. Errors with --filter-include"
    " or --filter-exclude.",
)
def add(
    name: str,
    group: str | None,
    ref_name: str | None,
    ref: str | None,
    sha: str | None,
    url: str | None,
    module_path: str | None,
    module_pairs: Sequence[str],
    pyproject: bool,
    nested: bool | None,
    filter_include: Sequence[str],
    filter_exclude: Sequence[str],
    no_filter: bool,
) -> None:
    """
    Add or update a module ref, or add a group with the group form.

    Module form: NAME --name REFNAME (--ref REF | --sha SHA) [--url URL]
    [--path PATH] [--pyproject] [--nested | --no-nested] [--filter-include
    PATH] [--filter-exclude PATH] [--no-filter]. --url and --path are
    required when the module is new and must match the declaration when
    given for an existing module. Re-adding an existing ref name updates its
    pin in place. The direction flags set the filter table of the pin: a
    given flag replaces the stored filter, --no-filter clears it, and an
    omitted flag keeps the stored value. The module is added to every
    existing group with the new ref; the first add creates the 'default'
    group and sets default-group. add never syncs: it writes the config,
    resolves the lock entry, and stops. On any failure the config file and
    foxy-project.lock are restored byte-identical.

    Group form: add group GROUP --module NAME=REF [--module ...] creates or
    replaces one group mapping; the mapping must name every declared module.
    """
    if name == "group":
        if group is not None:
            _add_group(root=_project_root(), group=group, module_pairs=module_pairs)
            return
        if module_pairs or ref_name is None:
            # either a missing GROUP argument or a module actually named 'group'
            # adding a ref, which always carries --name
            raise click.ClickException(
                "module add group requires a GROUP name:"
                " foxy-project module add group GROUP --module NAME=REF"
            )
    _add_module(
        root=_project_root(),
        name=name,
        group=group,
        ref_name=ref_name,
        ref=ref,
        sha=sha,
        url=url,
        module_path=module_path,
        module_pairs=module_pairs,
        pyproject=pyproject,
        nested=nested,
        filter_include=filter_include,
        filter_exclude=filter_exclude,
        no_filter=no_filter,
    )


@module.group(name="edit", help="Edit group mappings or the default group.")
def edit() -> None:
    pass


@edit.command(
    name="group",
    help="Edit one group's module-to-ref mapping or the default group.",
)
@click.argument("group")
@click.option(
    "--module",
    "module_pairs",
    multiple=True,
    metavar="NAME=REF",
    help="One module-to-ref entry to update; repeatable. The result must"
    " still name every declared module.",
)
@click.option(
    "--default",
    "set_default",
    is_flag=True,
    default=False,
    help="Set default-group to GROUP as well; usable alone to switch the"
    " default group without editing the mapping.",
)
def edit_group(group: str, module_pairs: Sequence[str], set_default: bool) -> None:
    """
    Update only the named modules of GROUP and keep the rest.

    --module NAME=REF is repeatable; every named module must be declared and
    name one of its refs. The result must still cover every declared module,
    or the command fails and writes nothing. At least one of --module or
    --default is required. --default sets default-group to GROUP; alone, it
    switches the default group and leaves the mapping untouched.
    """
    root = _project_root()
    if not module_pairs and not set_default:
        raise click.ClickException(
            "modules edit group requires at least one --module NAME=REF or --default"
        )
    config = _load_config()
    if group not in config.groups:
        raise click.ClickException(
            f"no group {group!r} in the project configuration; valid groups:"
            f" {_valid_groups_hint(config)}"
        )
    _, use_tool_name = _require_modules_file(root)
    if module_pairs:
        mapping = _parse_module_pairs(module_pairs, "modules edit group")
        _check_group_mapping(config, mapping, "modules edit group")
        new_mapping = {**config.groups[group], **mapping}
        missing = sorted(set(config.modules) - set(new_mapping))
        if missing:  # pragma: no cover - the existing group covers every module
            raise click.ClickException(
                f"group {group!r} must name every module; missing {', '.join(missing)}"
            )
        config_writing.write_group(
            root, group, new_mapping, use_tool_name=use_tool_name
        )
        entries = ", ".join(
            f"{module} = {new_mapping[module]}" for module in sorted(mapping)
        )
        click.echo(f"edited group {group!r}: {entries}")
    if set_default:
        config_writing.set_default_group(root, group, use_tool_name=use_tool_name)
        click.echo(f"set default-group = {group!r}")


@module.command(
    name="remove",
    help="Remove a module, one of its refs, or a group with 'remove group GROUP'.",
)
@click.argument("name")
@click.argument("group", required=False)
@click.option("--name", "ref_name", help="Remove only this ref of the module.")
@click.option(
    "--delete-checkout",
    is_flag=True,
    default=False,
    help="Also remove the checkout directory, the module's bare cache at its"
    " path key, every nested cache under that path, and its .gitignore line."
    " Refuses a dirty checkout unless --force.",
)
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="With --name REF, rewrite the groups that name the ref; with"
    " --delete-checkout, delete a dirty checkout as well.",
)
def remove(
    name: str,
    group: str | None,
    ref_name: str | None,
    delete_checkout: bool,
    force: bool,
) -> None:
    """
    Remove a module, one of its refs, or a group.

    Module form: remove NAME drops the module from every group and removes
    its lock entries; the checkout and its bare caches stay unless
    --delete-checkout, which removes the checkout directory, the module's
    cache and every nested cache under its path prefix, and the .gitignore
    line, refusing a dirty checkout unless --force.

    Ref form: remove NAME --name REF deletes one ref and its lock entries;
    it refuses while any group still names the ref, unless --force rewrites
    those groups, and refuses the module's last ref.

    Group form: remove group GROUP deletes one group; removing the
    default-group transfers the key to another group or clears it.
    """
    root = _project_root()
    if name == "group" and group is not None:
        _remove_group(root, group, ref_name, delete_checkout)
        return
    if group is not None:
        raise click.ClickException(
            f"{group!r} is only used with 'module remove group GROUP'"
        )
    config = _load_config()
    module = config.modules.get(name)
    if module is None:
        message = f"no module {name!r} in the project configuration"
        if name == "group":
            message += "; to remove a group, run foxy-project module remove group GROUP"
        raise click.ClickException(message)
    _, use_tool_name = _require_modules_file(root)
    if ref_name is not None:
        _remove_ref(
            root, config, module, ref_name, delete_checkout, force, use_tool_name
        )
    else:
        _remove_module(root, config, module, delete_checkout, force, use_tool_name)


@module.command(name="lock", help="Resolve config refs into foxy-project.lock.")
@click.argument("name", required=False)
def lock(name: str | None) -> None:
    """
    Resolve the configured module refs into the lock file.

    Ref pins resolve through git ls-remote to the ref tip, peeling
    annotated tags; sha pins are copied as-is. Without NAME every ref of
    every module is rewritten; with NAME every ref of that module is
    resolved and the rest of the lock is kept.
    """
    root = _project_root()
    selected = _selected(_load_config(), name)
    try:
        current = read_lock(root)
    except ModuleConfigError as error:
        raise click.ClickException(
            f"{error}; fix or remove {LOCK_FILE}, then re-run foxy-project module lock"
        ) from error
    if name is None:
        shas: dict[tuple[str, str], str] = {}
    else:
        shas = {key: sha for key, sha in current.shas.items() if key[0] != name}
    for module in selected.values():
        for ref_name, pin in module.refs.items():
            if pin.ref is not None:
                try:
                    sha = resolve_ref(module.url, pin.ref)
                except WorkspaceError as error:
                    raise click.ClickException(str(error)) from error
            elif pin.sha is not None:
                sha = pin.sha
            else:  # pragma: no cover - rejected by config validation
                raise click.ClickException(
                    f"module {module.name!r} ref {ref_name!r} must set exactly"
                    " one of 'ref' or 'sha'"
                )
            shas[(module.name, ref_name)] = sha
            click.echo(f"locked {module.name}.{ref_name} at {sha}")
    write_lock(Lock(shas), root)


@module.command(
    name="sync",
    help="Materialize checkouts for the selected or named group.",
)
@click.argument("group", required=False)
def sync(group: str | None) -> None:
    """
    Materialize the group's checkouts from the lock file, in place.

    Bare sync acts on the group recorded in .git/foxy-project/state.toml, else
    on the configuration default-group. sync GROUP records GROUP in the local
    state first, then materializes. Never re-resolves refs: each module is
    fetched and checked out at the locked sha of the ref the group selects,
    refusing a dirty checkout. Module paths are appended to .gitignore.

    A ref whose nested flag is set also syncs its nested content: the git
    submodules of the checkout, and the Foxy project it declares inside itself
    when it has one. Nested sync uses the nested configuration and its
    committed lock and default-group, never resolving refs. A nested failure
    folds into the module's error entry; the remaining modules still sync.
    """
    root = _project_root()
    config = _load_config()
    if not config.modules:
        click.echo("no modules configured")
        return
    try:
        if group is not None:
            if group not in config.groups:
                raise click.ClickException(
                    f"no group {group!r} in the project configuration; valid"
                    f" groups: {_valid_groups_hint(config)}"
                )
            state.write_selected_group(root, group)
            selected = group
        else:
            selected = state.resolve_selected_group(root, config)
    except state.StateError as error:
        raise click.ClickException(str(error)) from error
    if not (root / LOCK_FILE).exists():
        raise click.ClickException(
            f"{LOCK_FILE} is missing; run foxy-project module lock first"
        )
    try:
        current = read_lock(root)
    except ModuleConfigError as error:
        raise click.ClickException(
            f"{error}; fix or remove {LOCK_FILE}, then re-run foxy-project module lock"
        ) from error
    mapping = config.groups[selected]
    problems: list[str] = []
    for module in config.modules.values():
        if (module.name, mapping[module.name]) not in current.shas:
            problems.append(
                f"{module.name}: {LOCK_FILE} has no entry for ref"
                f" {mapping[module.name]!r}; run foxy-project module lock"
            )
    if problems:
        for problem in problems:
            click.echo(problem, err=True)
        raise SystemExit(1)
    errors: list[str] = []
    interrupted_name: str | None = None
    display = SyncDisplay(
        [module.name for module in config.modules.values()], group=selected
    )
    display.start()
    try:
        for module in config.modules.values():
            display.begin(module.name)
            ref_name = mapping[module.name]
            sha = current.shas[(module.name, ref_name)]
            cache = cache_path(root, module.path)
            ref_filter = module.refs[ref_name].filter
            try:
                migrate_cache(root, module.name, cache, module.path)
                materialize_checkout(
                    module.url,
                    sha,
                    module.path,
                    cache,
                    ref_filter,
                    on_frame=display.frame,
                    on_step=display.step,
                )
                ensure_ignored(root, module.path)
                if module.refs[ref_name].nested:
                    if has_submodules(module.path, ref_filter):
                        display.step("submodules")
                        sync_submodules(module.path, ref_filter, on_frame=display.frame)
                    if has_nested_project(module.path):
                        display.step("nested")
                        sync_nested(root, module.path, ref_filter=ref_filter)
            except KeyboardInterrupt:
                display.interrupted()
                interrupted_name = module.name
                break
            except (ModuleConfigError, WorkspaceError) as error:
                display.failed(str(error))
                errors.append(f"{module.name}: {error}")
            else:
                display.succeeded()
                if not display.live:
                    click.echo(f"synced {module.name} ({ref_name})")
    finally:
        display.stop()
    if interrupted_name is not None:
        display.print_summary(interrupted=interrupted_name, include_step_times=False)
        raise SystemExit(130)
    display.print_summary(include_step_times=display.live)
    if errors:
        raise SystemExit(1)


@module.command(
    name="use",
    help="Record GROUP as the active group without syncing.",
)
@click.argument("group")
def use(group: str) -> None:
    """
    Record GROUP as the active group in .git/foxy-project/state.toml.

    The command validates GROUP against the project configuration, then
    writes the state file. Bare sync, check, and list act on GROUP
    afterwards. It never materializes checkouts, never reads the lock file,
    and never touches default-group. Run foxy-project module sync to move
    the checkouts to GROUP. sync GROUP remains the one-step alternative
    that records and materializes in a single pass.
    """
    root = _project_root()
    config = _load_config()
    if group not in config.groups:
        raise click.ClickException(
            f"no group {group!r} in the project configuration; valid"
            f" groups: {_valid_groups_hint(config)}"
        )
    try:
        state.write_selected_group(root, group)
    except state.StateError as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"active group = {group!r}; run foxy-project module sync to materialize")


def _selected(config: ModulesConfig, name: str | None) -> dict[str, Module]:
    if name is None:
        return config.modules
    module = config.modules.get(name)
    if module is None:
        raise click.ClickException(f"no module {name!r} in the project configuration")
    return {name: module}


def _needs_sync(module: Module, locked_sha: str) -> bool:
    """True when the checkout is missing or HEAD differs from the locked sha."""
    if not module.path.exists():
        return True
    try:
        return head_sha(module.path) != locked_sha
    except WorkspaceError:
        return True


def _verify_checkout(
    root: Path, module: Module, ref_name: str, locked_sha: str
) -> list[str]:
    """The problems of one module checkout against the locked sha of its ref.

    The checkout must exist, its HEAD must equal the locked sha, and the
    path must not be tracked by the parent git repository. A dirty working
    tree is a warning, printed immediately and not a problem.
    """
    display = _display_path(root, module.path)
    if not module.path.exists():
        return [
            (
                f"{module.name}: checkout {display} is missing;"
                " run foxy-project module sync"
            )
        ]
    try:
        head = head_sha(module.path)
    except WorkspaceError as error:
        return [f"{module.name}: {error}"]
    problems: list[str] = []
    if head != locked_sha:
        problems.append(
            f"{module.name}: checkout {display} is at {head}, the selection"
            f" expects {locked_sha} for ref {ref_name!r};"
            " run foxy-project module sync"
        )
    if has_tracked_changes(module.path):
        click.echo(f"warning: the checkout {display} has uncommitted changes", err=True)
    try:
        tracked = is_tracked(root, module.path)
    except WorkspaceError as error:
        problems.append(f"{module.name}: {error}")
        return problems
    if tracked:
        problems.append(
            f"{module.name}: path {display} is tracked by the parent git"
            " repository; remove it from the index"
        )
    return problems


@module.command(
    name="check",
    help="Verify the active selection against the lock file.",
)
@click.option(
    "--sync",
    "do_sync",
    is_flag=True,
    default=False,
    help="Materialize missing and drifted checkouts from the selection."
    " Never rewrites the lock file.",
)
def check(do_sync: bool) -> None:
    """
    Verify the active selection: the group recorded in local state, else
    the configuration default-group.

    For each module, the checkout exists, HEAD equals the locked sha of
    the ref the selected group uses, the path is not tracked by the parent
    git repository, and the applied sparse patterns match the ref's filter:
    a drifted worktree is a failure naming the checkout. Unused refs are not
    checked. Any failure exits 1; dirty working trees are warnings only.

    A ref whose nested flag is set is verified deeper too: every submodule
    of the checkout is initialized and sits on the gitlink recorded in its
    commit, and every checkout of the Foxy project it declares inside itself
    exists at the sha its committed lock pins. --sync materializes missing
    and drifted checkouts, submodules included, through the same recursion,
    repairs filter drift by applying or disabling the filter, and never
    rewrites the lock file.
    """
    root = _project_root()
    config = _load_config()
    if not config.modules:
        click.echo("no modules configured")
        return
    try:
        selected = state.resolve_selected_group(root, config)
    except state.StateError as error:
        raise click.ClickException(str(error)) from error
    try:
        current = read_lock(root)
    except ModuleConfigError as error:
        raise click.ClickException(
            f"{error}; fix or remove {LOCK_FILE}, then re-run foxy-project module lock"
        ) from error
    mapping = config.groups[selected]
    problems: list[str] = []
    for module in config.modules.values():
        ref_name = mapping[module.name]
        locked_sha = current.shas.get((module.name, ref_name))
        if locked_sha is None:
            problems.append(
                f"{module.name}: {LOCK_FILE} has no entry for ref"
                f" {ref_name!r}; run foxy-project module lock"
            )
            continue
        ref_filter = module.refs[ref_name].filter
        if do_sync:
            if _needs_sync(module, locked_sha):
                try:
                    materialize_checkout(
                        module.url,
                        locked_sha,
                        module.path,
                        cache_path(root, module.path),
                        ref_filter,
                    )
                    ensure_ignored(root, module.path)
                except WorkspaceError as error:
                    problems.append(f"{module.name}: {error}")
                    continue
            else:
                # the checkout sits on the locked sha: repair filter drift
                # without moving HEAD
                try:
                    apply_ref_filter(module.path, ref_filter)
                except WorkspaceError as error:
                    problems.append(f"{module.name}: {error}")
                    continue
            if module.refs[ref_name].nested:
                try:
                    sync_submodules(module.path, ref_filter)
                    sync_nested(root, module.path, ref_filter=ref_filter)
                except (ModuleConfigError, WorkspaceError) as error:
                    problems.append(f"{module.name}: {error}")
                    continue
        problems.extend(_verify_checkout(root, module, ref_name, locked_sha))
        problems.extend(verify_filter(module.path, ref_filter))
        if module.refs[ref_name].nested and module.path.exists():
            problems.extend(verify_submodules(module.path, ref_filter))
            problems.extend(verify_nested(module.path, ref_filter=ref_filter))
    if problems:
        for problem in problems:
            click.echo(problem, err=True)
        raise SystemExit(1)
    click.echo(f"group {selected!r}: all {len(config.modules)} checkout(s) aligned")


def _list_filters(config: ModulesConfig) -> None:
    """Print one line per filtered ref, or the no-filters message."""
    lines: list[str] = []
    for module in config.modules.values():
        for ref_name, pin in module.refs.items():
            ref_filter = pin.filter
            if ref_filter is None:
                continue
            if ref_filter.include is not None:
                direction, entries = "include", ref_filter.include
            else:
                direction, entries = "exclude", ref_filter.exclude
            assert entries is not None  # a filter carries exactly one direction
            lines.append(f"{module.name}.{ref_name}: {direction} {', '.join(entries)}")
    if not lines:
        click.echo("no filters configured")
        return
    for line in lines:
        click.echo(line)


def _list_groups(config: ModulesConfig, selected: str | None) -> None:
    """Print every group's module-to-ref mapping, marking the selected group."""
    if not config.groups:
        click.echo("no groups configured")
        return
    for group, mapping in sorted(config.groups.items()):
        entries = ", ".join(
            f"{module} = {mapping[module]}" for module in sorted(mapping)
        )
        marker = " (selected)" if group == selected else ""
        click.echo(f"group {group!r}{marker}: {entries}")


@module.command(
    name="list",
    help="Show each module ref, or every group mapping with --groups.",
)
@click.option(
    "--groups",
    is_flag=True,
    default=False,
    help="Print every group's module-to-ref mapping and mark the selected group.",
)
@click.option(
    "--filters",
    is_flag=True,
    default=False,
    help="Print one line per filtered ref after the main output, with its"
    " direction and entries.",
)
def list_modules(groups: bool, filters: bool) -> None:
    """
    One row per module ref: name, ref name, git pin, path, and status
    (locked when the ref has a lock entry, unlocked otherwise).

    The ref the active selection uses is marked with '*' and the selected
    group is named below the table. --groups prints every group's
    module-to-ref mapping instead, marking the selected group. --filters
    prints one line per filtered ref after the main output, in the form
    name.ref: direction entry, entry, or "no filters configured" when no
    ref carries a filter. The flag composes with --groups and leaves the
    table and the group mapping unchanged.
    """
    root = _project_root()
    config = _load_config()
    try:
        selected: str | None = state.resolve_selected_group(root, config)
    except state.StateError:
        selected = None
    if groups:
        _list_groups(config, selected)
    elif not config.modules:
        click.echo("no modules configured")
    else:
        try:
            current = read_lock(root)
        except ModuleConfigError as error:
            raise click.ClickException(
                f"{error}; fix or remove {LOCK_FILE}, then re-run foxy-project"
                " module lock"
            ) from error
        mapping = config.groups.get(selected, {}) if selected is not None else {}
        headers = ("name", "ref", "pin", "path", "status")
        rows: list[tuple[str, ...]] = []
        for module in config.modules.values():
            for ref_name, pin in module.refs.items():
                marker = "*" if mapping.get(module.name) == ref_name else ""
                value = pin.ref if pin.ref is not None else (pin.sha or "")
                status = (
                    "locked" if (module.name, ref_name) in current.shas else "unlocked"
                )
                rows.append(
                    (
                        module.name,
                        f"{marker}{ref_name}",
                        f"{'ref' if pin.ref is not None else 'sha'} {value}",
                        _display_path(root, module.path),
                        status,
                    )
                )
        widths = [
            max(len(header), *(len(row[index]) for row in rows))
            for index, header in enumerate(headers)
        ]

        def _format(cells: tuple[str, ...]) -> str:
            return "  ".join(
                cell.ljust(width) for cell, width in zip(cells, widths, strict=True)
            ).rstrip()

        click.echo(_format(headers))
        for row in rows:
            click.echo(_format(row))
        if selected is not None:
            click.echo(f"selected group: {selected}")
        else:
            click.echo("no group selected; run foxy-project module sync GROUP")
    if filters:
        _list_filters(config)
