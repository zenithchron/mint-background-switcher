import re

import pytest

from mint_background_switcher.help_topics import (
    DEFAULT_TOPIC_KEY,
    TAB_TOPICS,
    HelpTopic,
    get_topic,
    list_topics,
    topic_for_tab,
)

EXPECTED_TOPIC_KEYS = (
    "getting-started",
    "sources",
    "layout",
    "overlays",
    "rotation",
    "conditions",
    "never-show-again",
    "collections",
    "storage",
    "updates-about",
    "black-screen",
    "clear-background",
    "troubleshooting",
)


def test_topics_are_the_thirteen_expected_in_order():
    topics = list_topics()
    assert [topic.key for topic in topics] == list(EXPECTED_TOPIC_KEYS)


def test_every_topic_has_stable_key_and_nonempty_text():
    keys = set()
    for topic in list_topics():
        assert isinstance(topic, HelpTopic)
        assert topic.key and " " not in topic.key
        assert topic.key == topic.key.casefold()
        assert topic.key not in keys, f"duplicate topic key {topic.key}"
        keys.add(topic.key)
        assert topic.title.strip(), topic.key
        assert topic.summary.strip(), topic.key
        assert topic.body.strip(), f"{topic.key} has an empty body"
        # Bodies are plain text: no markup that would render oddly in a
        # terminal or the Tk Text widget.
        assert not topic.body.startswith("#"), topic.key
        assert "`" not in topic.body, topic.key


def test_every_settings_tab_maps_to_an_existing_topic():
    keys = {topic.key for topic in list_topics()}
    assert set(TAB_TOPICS) == {
        "sources",
        "layout",
        "overlays",
        "rotation",
        "conditions",
        "excluded",
        "collections",
        "storage",
        "about",
    }
    for tab_key, topic_key in TAB_TOPICS.items():
        assert topic_key in keys, f"tab {tab_key} maps to unknown topic {topic_key}"


def test_default_topic_exists_and_fallbacks_resolve():
    assert get_topic(DEFAULT_TOPIC_KEY) is not None
    assert topic_for_tab(None).key == DEFAULT_TOPIC_KEY
    assert topic_for_tab("").key == DEFAULT_TOPIC_KEY
    assert topic_for_tab("nonsense-tab").key == DEFAULT_TOPIC_KEY
    assert topic_for_tab("sources").key == "sources"
    assert topic_for_tab("about").key == "updates-about"


@pytest.mark.parametrize("lookup", ["sources", "SOURCES", "Sources", "Picture sources"])
def test_get_topic_matches_key_and_title_case_insensitively(lookup):
    assert get_topic(lookup).key == "sources"


def test_get_topic_rejects_unknown_and_blank_input():
    assert get_topic("no-such-topic") is None
    assert get_topic("") is None
    assert get_topic("   ") is None


def test_bodies_keep_the_key_facts_accurate():
    bodies = {topic.key: topic.body for topic in list_topics()}
    # Hotkey defaults must stay in sync with the config defaults.
    for fragment in ("Ctrl+Alt+N", "Ctrl+Alt+P", "Ctrl+Alt+B", "Ctrl+Alt+Left", "Ctrl+Alt+R"):
        assert fragment in bodies["rotation"], fragment
        assert fragment in bodies["getting-started"] or fragment in bodies["rotation"]
    assert "Save & Apply Now" in bodies["getting-started"]
    assert "10 minutes by default" in bodies["getting-started"]
    assert "Add folder..." in bodies["getting-started"]
    assert "Register hotkeys" in bodies["rotation"]
    assert "Black Screen" in bodies["black-screen"]
    # The overlay calendar card offers a view choice: one month (current,
    # the default) or three months, both drawn by the overlay engine.
    assert "one month (current, the default) or three months" in bodies["overlays"]
    assert "today highlighted" in bodies["overlays"]
    # Button labels the help quotes must match the real UI.
    assert "Clear All..." in bodies["never-show-again"]
    # Storage paths the help promises must be the real ones.
    assert "~/.config/mint-background-switcher/config.json" in bodies["storage"]
    assert "~/.cache/" in bodies["storage"]
    # The updates help must point at the managed install, not PyPI.
    assert "pip install" not in bodies["updates-about"]
    assert "~/.local/bin/mint-background-switcher" in bodies["updates-about"]
    # Web source limits stay in sync with the shipped constants.
    assert "20" in bodies["sources"]
    assert "24 hours" in bodies["sources"]
    # The CLI surface the help documents must exist.
    for command in ("mint-background-switcher help", "mint-background-switcher status"):
        assert command in bodies["troubleshooting"] or command in bodies["updates-about"] or any(
            command in body for body in bodies.values()
        )


def test_help_text_never_contains_private_material():
    # Structural patterns only: never embed specific private names or
    # internal identifiers in this public repo (that would be the leak
    # this scan is meant to catch).
    forbidden = re.compile(
        r"(/home/[a-z0-9_]+|/Users/[a-z0-9_]+|github_pat_[A-Za-z0-9_-]+|"
        r"ghp_[A-Za-z0-9]{10,}|"
        r"\b100\.(6[4-9]|[7-9]\d)\.\d{1,3}\.\d{1,3}\b|\b192\.168\.|\b172\.(1[6-9]|2\d|3[01])\.)",
        re.IGNORECASE,
    )
    for topic in list_topics():
        text = f"{topic.title}\n{topic.summary}\n{topic.body}"
        assert not forbidden.search(text), f"private material in topic {topic.key}"
