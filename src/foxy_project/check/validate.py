# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from foxy_project.changelog.domain_model import ChangeType
from foxy_project.changelog.parsing import parse_conventional_commit
from foxy_project.check.result import CheckResult


def check_message(message: str) -> CheckResult:
    """Check a commit message the same way the changelog would parse it.

    Returns a CheckResult carrying the parsed fields, whether the message is
    valid, and every problem found.
    """
    parsed = parse_conventional_commit(message)
    problems: list[str] = []

    if not parsed.matched:
        problems.append(
            "message does not match the conventional commit pattern "
            "'<type>(<scope>)!?: <description>'"
        )
    else:
        known_types = {change_type.value for change_type in ChangeType}
        if parsed.type not in known_types:
            problems.append(
                f"unknown type '{parsed.type}'; expected one of: {', '.join(sorted(known_types))}"
            )
        if not parsed.description.strip():
            problems.append("description is empty")

    return CheckResult.from_parsed(parsed, problems)
