# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from foxy_project.changelog.parsing import ParsedCommit


@dataclass(frozen=True)
class CheckResult:
    """The result of checking a commit message.

    Carries the outcome of the check (valid / problems) together with the
    parsing metadata as a nested group:

    .. code-block:: json

        {
          "valid": true,
          "problems": [],
          "parsing": {
            "matched": true,
            "type": "feat",
            "scope": "sender",
            "variant": "email",
            "description": "add the sender",
            "body": "",
            "footer": ""
          }
        }
    """

    valid: bool
    problems: tuple[str, ...]
    parsed: ParsedCommit

    @classmethod
    def from_parsed(cls, parsed: ParsedCommit, problems: Sequence[str]) -> CheckResult:
        """Build a CheckResult from a parsed commit message and validation problems."""
        problems = tuple(problems)
        return cls(
            valid=not problems,
            problems=problems,
            parsed=parsed,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-serializable representation."""
        return {
            "valid": self.valid,
            "problems": list(self.problems),
            "parsing": self.parsed.to_dict(),
        }

    def to_json(self) -> str:
        """Return the JSON representation, ready to print or pipe to a script."""
        return json.dumps(self.to_dict(), indent=2)
