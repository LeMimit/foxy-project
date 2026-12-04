# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import click

from foxy_project.check.validate import check_message


@click.command(help="Check that a commit message is well formatted for the changelog.")
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    default=False,
    help="Output the result as JSON (valid flag, problems and parsing metadata).",
)
@click.argument("message")
def check(message: str, json_output: bool) -> None:
    """Check that MESSAGE can be well parsed as a conventional commit."""
    result = check_message(message)

    if json_output:
        click.echo(result.to_json())
        if not result.valid:
            raise SystemExit(1)
        return

    if not result.valid:
        click.echo("Commit message is not well formatted:", err=True)
        for problem in result.problems:
            click.echo(f"  - {problem}", err=True)
        raise SystemExit(1)

    parsed = result.parsed
    click.echo("Commit message is well formatted.")
    click.echo(f"  type:        {parsed.type}")
    click.echo(f"  scope:       {parsed.scope or '(none)'}")
    click.echo(f"  variant:     {parsed.variant or '(none)'}")
    click.echo(f"  description: {parsed.description}")
    if parsed.footer:
        click.echo(f"  footer:      {parsed.footer}")
