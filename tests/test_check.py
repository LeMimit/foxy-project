# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json

import pytest

from click.testing import CliRunner

from foxy_project.__main__ import cli as main


@pytest.fixture
def runner():
    return CliRunner(mix_stderr=False)


@pytest.mark.parametrize(
    "message",
    [
        "feat: add new feature",
        "fix: handle edge case",
        "chore: maintenance",
        "feat(scope): add feature",
        "feat(email/sender): add sender",
        "fix(api)!: breaking change",
    ],
)
def test_check_valid_message(runner, message):
    result = runner.invoke(main, ["check", message])
    assert result.exit_code == 0
    assert "is well formatted" in result.output


def test_check_shows_parsed_fields(runner):
    result = runner.invoke(main, ["check", "feat(email/sender): add sender"])
    assert result.exit_code == 0
    assert "type:        feat" in result.output
    assert "scope:       sender" in result.output
    assert "variant:     email" in result.output
    assert "description: add sender" in result.output


def test_check_reports_unknown_type(runner):
    result = runner.invoke(main, ["check", "notknown: add thing"])
    assert result.exit_code == 1
    assert "unknown type 'notknown'" in result.stderr


def test_check_reports_pattern_mismatch(runner):
    result = runner.invoke(main, ["check", "just a plain message"])
    assert result.exit_code == 1
    assert "does not match the conventional commit pattern" in result.stderr


def test_check_reports_malformed_message(runner):
    result = runner.invoke(main, ["check", "feat:"])
    assert result.exit_code == 1
    assert "does not match the conventional commit pattern" in result.stderr


@pytest.mark.parametrize(
    "message, expected_type, expected_scope, expected_variant, expected_description",
    [
        ("feat: add new feature", "feat", "", "", "add new feature"),
        ("feat(email/sender): add sender", "feat", "sender", "email", "add sender"),
        ("fix(api)!: breaking change", "fix", "api", "", "breaking change"),
    ],
)
def test_check_json_output(
    runner,
    message,
    expected_type,
    expected_scope,
    expected_variant,
    expected_description,
):
    result = runner.invoke(main, ["check", "--json", message])
    assert result.exit_code == 0
    output = json.loads(result.output)
    assert output["valid"] is True
    assert output["problems"] == []
    assert output["parsing"]["matched"] is True
    assert output["parsing"]["type"] == expected_type
    assert output["parsing"]["scope"] == expected_scope
    assert output["parsing"]["variant"] == expected_variant
    assert output["parsing"]["description"] == expected_description


def test_check_json_output_invalid(runner):
    result = runner.invoke(main, ["check", "--json", "notknown: add thing"])
    assert result.exit_code == 1
    output = json.loads(result.output)
    assert output["valid"] is False
    assert output["parsing"]["matched"] is True
    assert output["parsing"]["type"] == "notknown"
    assert len(output["problems"]) == 1
    assert "unknown type 'notknown'" in output["problems"][0]


def test_check_json_output_pattern_mismatch(runner):
    result = runner.invoke(main, ["check", "--json", "just a plain message"])
    assert result.exit_code == 1
    output = json.loads(result.output)
    assert output["valid"] is False
    assert output["parsing"]["matched"] is False
    assert output["parsing"]["type"] == ""
    assert output["parsing"]["description"] == ""
    assert len(output["problems"]) == 1
    assert "does not match the conventional commit pattern" in output["problems"][0]


def test_check_json_output_multiline_footer(runner):
    result = runner.invoke(
        main, ["check", "--json", "feat: add thing\n\nBREAKING CHANGE: details"]
    )
    assert result.exit_code == 0
    output = json.loads(result.output)
    assert output["valid"] is True
    assert output["parsing"]["footer"] == "BREAKING CHANGE: details"
    assert output["parsing"]["body"] == ""


def test_check_result_model():
    from foxy_project.check.validate import check_message

    result = check_message("feat(email/sender): add sender")
    assert result.valid is True
    assert result.problems == ()
    assert result.parsed.type == "feat"
    assert result.parsed.scope == "sender"
    assert result.parsed.variant == "email"

    data = result.to_dict()
    assert data == {
        "valid": True,
        "problems": [],
        "parsing": {
            "matched": True,
            "type": "feat",
            "scope": "sender",
            "variant": "email",
            "description": "add sender",
            "body": "",
            "footer": "",
        },
    }
    assert json.loads(result.to_json()) == data


def test_check_result_invalid_problem_serialization():
    from foxy_project.check.validate import check_message

    result = check_message("notknown: add thing")
    assert result.valid is False
    assert result.problems
    data = result.to_dict()
    assert data["valid"] is False
    assert data["problems"] == list(result.problems)
    assert json.loads(result.to_json()) == data
