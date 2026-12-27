# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Write the foxy-project.toml configuration file with tomlkit.

init builds one mapping per section, keys in configuration reference order.
The writer renders each mapping as a table and writes the document to
``<root>/foxy-project.toml``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import tomlkit

from foxy_project.config.pyproject_reading import FOXY_PROJECT_TOML


if TYPE_CHECKING:
    from collections.abc import Mapping


def write_config(
    root: Path,
    changelog: Mapping[str, str | bool],
    version: Mapping[str, str | bool],
) -> Path:
    """
    Write the ``[changelog]`` and ``[version]`` tables to ``root/foxy-project.toml``.

    Each mapping renders as one table, keys in mapping order. Returns the
    path written.
    """
    document = tomlkit.document()
    for name, values in (("changelog", changelog), ("version", version)):
        table = tomlkit.table()
        for key, value in values.items():
            table[key] = value
        document[name] = table
    path = root / FOXY_PROJECT_TOML
    path.write_text(tomlkit.dumps(document), encoding="utf-8")
    return path
