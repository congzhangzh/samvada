"""Short names espeak reads wrong, respelled so that it reads them right.

espeak, Kokoro's English reader, spells capitals inside some sentences and reads them as a word
in others: "The CI is ready" is right, "CI" alone is "sigh" (and an English word inside Chinese
text always reaches it alone); "RAM" alone is right, "the RAM" is spelled out. Each respelling
below was measured alone, in the middle, at the end and before a comma. Only names it gets wrong
are here: API, PR, URL, GitHub and most others are right as they are. Case matters: `ram` and
`arm` are words, and `Mr` is a person.
"""

from __future__ import annotations

import re

SAY = {
    # spelled letter by letter ("eye" for a last I: "C-I" loses its stress inside a sentence)
    "CI": "C-eye", "CLI": "C-L-eye", "TUI": "T-U-eye", "IDE": "I-D-E", "UX": "U-X", "AWS": "A-W-S",
    "ASR": "A-S-R", "MR": "M-R", "IoT": "I-O-T", "uvx": "U-V-X", "QA": "Q-eigh", "IDs": "I-D's", "PRs": "P-R's",
    # read as words
    "RAM": "ram", "LAN": "lan", "ARM": "arm", "NUC": "nuck", "SaaS": "sass",
    # names with a way of their own
    "PyPI": "pie P-eye", "nginx": "engine X", "NGINX": "engine X", "K8s": "Kubernetes",
    "stdin": "standard in", "stdout": "standard out",
}
# a whole name, also in the plural and before digits (ARM64); never inside a longer word or an
# address (my_CI, CI.yml), and "MR Smith" stays a person
_NAME = re.compile(r"(?<![\w.@])(?!MR\.? [A-Z][a-z])("
                   + "|".join(sorted(map(re.escape, SAY), key=len, reverse=True))
                   + r")(s)?(?![A-Za-z_@]|\.\w)")


def respell(text: str) -> str:
    """The text with those names respelled for espeak."""
    return _NAME.sub(lambda m: SAY[m[1]] + ("'s" if m[2] else ""), text)
