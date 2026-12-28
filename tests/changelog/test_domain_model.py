# SPDX-FileCopyrightText: 2016-2024 Michael Bryan <michaelfbryan@gmail.com> - Ken Mijime <kenaco666@gmail.com>
# SPDX-FileCopyrightText: 2024-present Fabien Hermitte
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from datetime import date
from datetime import timedelta

import pytest

from foxy_project.changelog.domain_model import Changelog


def test_empty_changelog():
    changelog = Changelog()
    assert changelog.title == "Changelog"
    assert changelog.description == ""
    assert changelog.releases == ()


def test_changelog_add_note_without_release():
    changelog = Changelog()
    with pytest.raises(ValueError):
        changelog.add_note(sha="", change_type="feat", description="")


def test_changelog_add_note():
    changelog = Changelog()
    changelog.add_release(title="Unreleased", tag="HEAD", date=date.today(), sha="")
    changelog.add_note(sha="123", change_type="fix", description="")
    changelog.add_note(sha="345", change_type="feat", description="")
    # unsupported_type should be ignored
    changelog.add_note(sha="567", change_type="unsupported_type", description="")

    releases = changelog.releases
    assert len(releases) == 1
    assert releases[0].title == "Unreleased"
    assert releases[0].tag == "HEAD"
    assert len(releases[0].fixes) == 1
    assert releases[0].fixes[0].sha == "123"
    assert len(releases[0].features) == 1
    assert releases[0].features[0].sha == "345"
    assert len(releases[0]._notes) == 2  # pylint: disable=protected-access


def test_changelog_sorted_releases():
    changelog = Changelog()
    changelog.add_release(title="1.2.3", tag="1.2.3", date=date.today(), sha="123")
    changelog.add_release(
        title="1.1.1", tag="1.1.1", date=date.today() - timedelta(days=1), sha="456"
    )
    releases = changelog.releases

    assert len(releases) == 2
    assert releases[0].title == "1.2.3"
    assert releases[1].title == "1.1.1"
    assert releases[0].tag == "1.2.3"
    assert releases[1].tag == "1.1.1"


def test_note_with_variant():
    """Test that Note can be created with variant field."""
    changelog = Changelog()
    changelog.add_release(title="1.0.0", tag="1.0.0", date=date.today(), sha="abc")
    changelog.add_note(
        sha="123",
        change_type="feat",
        description="add feature",
        variant="message",
        scope="parser",
    )
    release = changelog.releases[0]
    note = release.features[0]
    assert note.variant == "message"
    assert note.scope == "parser"
    assert note.description == "add feature"


def test_note_without_variant():
    """Test that Note without variant has empty variant field."""
    changelog = Changelog()
    changelog.add_release(title="1.0.0", tag="1.0.0", date=date.today(), sha="abc")
    changelog.add_note(sha="123", change_type="feat", description="add feature")
    release = changelog.releases[0]
    note = release.features[0]
    assert note.variant == ""


def test_release_variants():
    """Test that Release.variants() returns unique variants."""
    changelog = Changelog()
    changelog.add_release(title="1.0.0", tag="1.0.0", date=date.today(), sha="abc")
    changelog.add_note(sha="1", change_type="feat", description="f1", variant="message")
    changelog.add_note(sha="2", change_type="fix", description="f2", variant="email")
    changelog.add_note(sha="3", change_type="feat", description="f3", variant="message")
    changelog.add_note(sha="4", change_type="chore", description="f4")
    release = changelog.releases[0]
    variants = release.variants()
    assert variants == ["email", "message"]


def test_release_notes_by_variant():
    """Test that Release.notes_by_variant() filters correctly."""
    changelog = Changelog()
    changelog.add_release(title="1.0.0", tag="1.0.0", date=date.today(), sha="abc")
    changelog.add_note(sha="1", change_type="feat", description="f1", variant="message")
    changelog.add_note(sha="2", change_type="fix", description="f2", variant="email")
    changelog.add_note(sha="3", change_type="feat", description="f3", variant="message")
    release = changelog.releases[0]
    message_notes = release.notes_by_variant("message")
    assert len(message_notes) == 2
    assert all(n.variant == "message" for n in message_notes)
    email_notes = release.notes_by_variant("email")
    assert len(email_notes) == 1
    assert email_notes[0].variant == "email"


def test_release_has_variant():
    """Test that Release.has_variant() works correctly."""
    changelog = Changelog()
    changelog.add_release(title="1.0.0", tag="1.0.0", date=date.today(), sha="abc")
    changelog.add_note(sha="1", change_type="feat", description="f1", variant="message")
    release = changelog.releases[0]
    assert release.has_variant("message")
    assert not release.has_variant("email")
