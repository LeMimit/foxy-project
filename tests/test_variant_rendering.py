# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

"""Tests for variant/scope changelog rendering."""

from __future__ import annotations

from datetime import date

import pytest

from foxy_project.changelog.domain_model import Changelog
from foxy_project.changelog.presenter import MarkdownPresenter


@pytest.fixture
def markdown_presenter():
    return MarkdownPresenter("compact")


def test_changelog_with_variant_notes(markdown_presenter):
    """Test that notes with variants are grouped under variant headers."""
    changelog = Changelog("Changelog")
    changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 1), "abc123")
    changelog.add_note("sha1", "feat", "add message feature", variant="message")
    changelog.add_note("sha2", "feat", "add email feature", variant="email")
    changelog.add_note("sha3", "fix", "fix message bug", variant="message")

    markdown = markdown_presenter.present(changelog)

    # Verify variant sections exist
    assert "### message" in markdown
    assert "### email" in markdown

    # Verify notes are under correct variant
    # Email comes first alphabetically
    email_section = markdown.split("### email")[1].split("### message")[0]
    assert "add email feature" in email_section
    assert "add message feature" not in email_section
    assert "fix message bug" not in email_section

    message_section = markdown.split("### message")[1]
    assert "add message feature" in message_section
    assert "fix message bug" in message_section
    assert "add email feature" not in message_section


def test_changelog_without_variant_notes(markdown_presenter):
    """Test that notes without variants are rendered without variant headers."""
    changelog = Changelog("Changelog")
    changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 1), "abc123")
    changelog.add_note("sha1", "feat", "add feature")
    changelog.add_note("sha2", "fix", "fix bug")

    markdown = markdown_presenter.present(changelog)

    # No variant headers should exist
    assert "### message" not in markdown
    assert "### email" not in markdown

    # Notes should be in general sections
    assert "### New features 🚀" in markdown
    assert "### Fixes 🐞" in markdown
    assert "add feature" in markdown
    assert "fix bug" in markdown


def test_changelog_mixed_variant_and_non_variant(markdown_presenter):
    """Test changelog with both variant and non-variant notes."""
    changelog = Changelog("Changelog")
    changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 1), "abc123")
    changelog.add_note("sha1", "feat", "add message feature", variant="message")
    changelog.add_note("sha2", "chore", "general maintenance")
    changelog.add_note("sha3", "fix", "fix message bug", variant="message")

    markdown = markdown_presenter.present(changelog)

    # Variant section should exist
    assert "### message" in markdown
    assert "add message feature" in markdown
    assert "fix message bug" in markdown

    # Non-variant notes should be in general sections
    assert "general maintenance" in markdown


def test_changelog_variant_with_no_changes_of_type(markdown_presenter):
    """Test that variant sections only show change types that have notes."""
    changelog = Changelog("Changelog")
    changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 1), "abc123")
    changelog.add_note("sha1", "feat", "add message feature", variant="message")
    # No fixes for message variant

    markdown = markdown_presenter.present(changelog)

    # Feature section should exist under message variant
    message_section = markdown.split("### message")[1]
    assert "#### New features 🚀" in message_section
    assert "add message feature" in message_section

    # Fix section should not exist under message variant
    assert "#### Fixes 🐞" not in message_section


def test_changelog_multiple_variants_different_types(markdown_presenter):
    """Test multiple variants with different change types."""
    changelog = Changelog("Changelog")
    changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 1), "abc123")
    changelog.add_note("sha1", "feat", "add message feature", variant="message")
    changelog.add_note("sha2", "fix", "fix email bug", variant="email")
    changelog.add_note("sha3", "test", "add message tests", variant="message")

    markdown = markdown_presenter.present(changelog)

    # Both variants should exist
    assert "### message" in markdown
    assert "### email" in markdown

    # Email comes first alphabetically, should only have fixes
    email_section = markdown.split("### email")[1].split("### message")[0]
    assert "#### Fixes 🐞" in email_section
    assert "fix email bug" in email_section
    assert "#### New features 🚀" not in email_section

    # Message should have features and tests
    message_section = markdown.split("### message")[1]
    assert "#### New features 🚀" in message_section
    assert "#### Tests 🧪" in message_section
    assert "add message feature" in message_section
    assert "add message tests" in message_section


def test_changelog_variant_with_scope(markdown_presenter):
    """Test variant notes with scope still show scope correctly."""
    changelog = Changelog("Changelog")
    changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 1), "abc123")
    changelog.add_note("sha1", "feat", "add feature", variant="message", scope="parser")
    changelog.add_note("sha2", "fix", "fix bug", variant="message", scope="renderer")

    markdown = markdown_presenter.present(changelog)

    # Both scope and variant should be present
    assert "### message" in markdown
    assert "**parser**" in markdown
    assert "**renderer**" in markdown
    assert "add feature" in markdown
    assert "fix bug" in markdown


def test_changelog_empty_variant_not_rendered(markdown_presenter):
    """Test that empty variant string doesn't create a variant section."""
    changelog = Changelog("Changelog")
    changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 1), "abc123")
    changelog.add_note("sha1", "feat", "add feature", variant="")
    changelog.add_note("sha2", "feat", "add another feature", variant=None)

    markdown = markdown_presenter.present(changelog)

    # Should be in general section, not a variant section
    assert "### New features 🚀" in markdown
    assert "add feature" in markdown
    assert "add another feature" in markdown


def test_changelog_variant_ordering(markdown_presenter):
    """Test that variants are rendered in sorted order."""
    changelog = Changelog("Changelog")
    changelog.add_release("1.0.0", "v1.0.0", date(2024, 1, 1), "abc123")
    changelog.add_note("sha1", "feat", "zebra feature", variant="zebra")
    changelog.add_note("sha2", "feat", "apple feature", variant="apple")
    changelog.add_note("sha3", "feat", "mango feature", variant="mango")

    markdown = markdown_presenter.present(changelog)

    # Variants should be in alphabetical order
    apple_pos = markdown.find("### apple")
    mango_pos = markdown.find("### mango")
    zebra_pos = markdown.find("### zebra")

    assert apple_pos < mango_pos < zebra_pos
