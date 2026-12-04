# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import logging
import re

from dataclasses import dataclass
from typing import Any


logger = logging.getLogger(__name__)


# TODO this is less restrictive version of re. I have somewhere more restrictive one, maybe as option?
PATTERN = re.compile(r"^(\w+)(\([\w\-./]+\))?!?: (.*)(\n\n[\w\W]*)?$")
FOOTER_PATTERN = re.compile(
    r"^(\n\n[\w\W]+?)?(\n\n([a-zA-Z-]+|BREAKING[- ]CHANGE)(: | #)[\w\W]+)$"
)


@dataclass(frozen=True)
class ParsedCommit:
    """The result of parsing a commit message, as used to generate a changelog."""

    type: str
    scope: str
    variant: str
    description: str
    body: str
    footer: str
    matched: bool

    @property
    def is_formatted(self) -> bool:
        """Whether the message matched the pattern and has a type and description."""
        return self.matched and bool(self.type) and bool(self.description.strip())

    def to_dict(self) -> dict[str, Any]:
        """Return the parsing metadata as a JSON-serializable dict."""
        return {
            "matched": self.matched,
            "type": self.type,
            "scope": self.scope,
            "variant": self.variant,
            "description": self.description,
            "body": self.body,
            "footer": self.footer,
        }


def parse_conventional_commit(message: str) -> ParsedCommit:
    """Parse a commit message the same way the changelog generation does."""
    type_ = scope = variant = description = body_footer = body = footer = ""
    match = PATTERN.match(message.strip())
    if match:
        type_, scope, description, body_footer = match.groups(default="")
    else:
        logger.debug("Commit message did not match expected pattern: %s", message)
    if scope:
        scope = scope[1:-1]
        # Parse variant/scope syntax
        if "/" in scope:
            parts = scope.split("/", 1)
            variant = parts[0]
            scope = parts[1]
    if body_footer:
        bf_match = FOOTER_PATTERN.match(body_footer)
        if bf_match:
            result = bf_match.groups(default="")
            body = result[0][2:]
            footer = result[1][2:]
        else:
            body = body_footer[2:]
    return ParsedCommit(
        type=type_,
        scope=scope,
        variant=variant,
        description=description,
        body=body,
        footer=footer,
        matched=match is not None,
    )
