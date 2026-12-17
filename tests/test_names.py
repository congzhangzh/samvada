"""Short names espeak misreads, respelled for it (names.py)."""

from __future__ import annotations

import pytest

from samvada import kokoro
from samvada.names import respell


@pytest.mark.parametrize("text, want", [
    ("CI", "C-eye"), ("The CI is green.", "The C-eye is green."), ("CI/CD", "C-eye/CD"),
    ("Two CIs and three PRs.", "Two C-eye's and three P-R's."),
    ("It is on PyPI.", "It is on pie P-eye."), ("An ARM64 laptop", "An arm64 laptop"),
    ("The RAM, the LAN", "The ram, the lan"), ("MR and MRI scans", "M-R and MRI scans"),
])
def test_respelled(text, want):
    assert respell(text) == want


@pytest.mark.parametrize("text", [
    "MR Smith", "MR. Smith", "Mr Smith", "my_CI", "CI.yml", "me@CI", "CITY", "a PR and an ID",
    "the API, a URL on GitHub", "ram, lan and arm", "ARMY"])
def test_left_as_it_is(text):
    assert respell(text) == text


def test_the_english_inside_chinese_is_respelled_too():
    read = kokoro.english_reader(set("abcdefghijklmnopqrstuvwxyz- "), lambda t: t.lower())
    assert read("CI") == "c-eye"


def test_english_speech_is_respelled_and_french_is_not(tmp_path):
    class K:
        def create(self, text, voice, lang):
            said.append(text)
            raise StopIteration
    said = []
    e = kokoro.Engine.__new__(kokoro.Engine)
    e.g2p, e.k = None, K()
    for voice in ("af_heart", "ff_siwis"):
        with pytest.raises(StopIteration):
            e.speak("CI", voice, str(tmp_path / "x.wav"))
    assert said == ["C-eye", "CI"]
