# Samvada

**A voice for AI agents, offline first.** The agent decides what to say; Samvada decides
whether, where and how it is heard. *Samvada* (संवाद, *saṃvāda*) means dialogue.

- **Offline first.** Local voices (Kokoro, Piper) for English, Chinese, Japanese and French,
  each a pack you add once. Online voices (edge-tts) are **off by default**, so your text never leaves
  the machine unless you turn them on.
- **Plays only where you are.** Silent when the screen is locked, when you are muted, or when
  your last input came from your phone instead of this desk. Silence is never an error.
- **One call, every language.** The caller passes all its languages in order; Samvada skips
  the ones that are off or have no voice installed.
- **Almost no dependencies.** The package is pure Python and needs only `prompt_toolkit`, for the
  voice picker's screen; each voice engine runs in its own folder, with pinned versions.

Status: alpha. Linux (GNOME) is the tested platform.

## Install

```bash
uv tool install samvada          # or: pip install samvada
samvada voices add en zh ja fr   # once, the languages you want: each voice and its engine
samvada voices add en zh --piper   # optional: the smaller Piper voices, Kokoro's fallback
samvada voices pick              # optional: listen, and choose each language's voice
```

English, Chinese and French speak with **Kokoro** (Apache-2.0, full fp32 models: en 354 MB, zh
379 MB, fr inside en's, and its engine), the best sound here; Japanese with Piper Plus. Short of
disk or bandwidth, `--piper` installs **Piper** for them instead; with both installed, Piper
speaks when Kokoro fails (`samvada status` shows each language's order; `samvada doctor` says
which language has no such backup).

`samvada voices pick` picks any installed voice of either family, in a full screen with keys and
mouse on Linux, macOS and Windows (10 and later, x64 and ARM64; nothing more to install). `samvada profile use balanced`
puts Piper first for every language, `samvada profile use kokoro` puts Kokoro back.

**Upgrading?** Nothing is downloaded by itself. Where Kokoro is already installed it now speaks
first, unless you chose voices of your own: those stay. Where only Piper is, Piper keeps
speaking until you run `samvada voices add en zh`.

**Updates.** `samvada update` looks on PyPI, shows what is new, asks, and installs a newer release: only a file whose
SHA-256 and signature (PyPI's attestation) prove that this project's own release workflow built it, and the version
before comes back by itself when the new one does not start (`--back`: one step back, later). No update check happens
unless you run it or turn it on with `samvada update --auto-check on` (off by default; then once a day, after a command
at a terminal). The look is a plain read of PyPI, and of GitHub for the notes: they see your internet address, as any
web page does, and nothing about this computer is sent. Installed by pip, pipx or as a bundle, or on Windows, it says
what to run.

**Offline, no Python needed:** the standalone bundles on each GitHub release (Linux x86_64 and
arm64, macOS arm64, Windows x64 and ARM64; about 1.4 GB) hold their own Python, both voice
families for every language with their engines, and the picker. A bundle starts on the
`kokoro` profile; unpack it anywhere and run `bin/samvada` (`bin\samvada.cmd` on Windows).

Each voice pack is one wheel on samvada's GitHub release `voices-<version>` (Kokoro: en, which
fr shares, 327 MB, zh 341; Piper Plus: ja 38; Piper: en 106, zh 172, fr 58). `samvada voices
add` downloads it, checks it against the sha256 Samvada pins, and installs every file only after
checking it against `voices.lock`; if GitHub fails, it takes the same files from Hugging Face one
by one. `SAMVADA_VOICES_URL` points it at a mirror
of the release. A wheel can also be installed with pip (`pip install <its URL>`); `samvada`
then takes the voice from it with no network.

## Use

```bash
samvada speak en "Hello" zh "你好"   # plays in this order, then exits
samvada update                      # a newer release? shows what is new, then asks
samvada status                      # where the voice goes now, and why
samvada mute "watching TV"          # silent until `samvada unmute`
samvada lang --disable-fr           # skip a language (the caller still passes it);
                                    #   several at once: --enable-zh --disable-ja
samvada lang --list                 # every language: on or off, set where, its voice pack
samvada --session mute              # the same, for this terminal session only; a mute also
                                    #   stops the sentence being spoken now
samvada online fallback             # allow edge-tts for a language that fails offline
                                    #   (needs: pip install 'samvada[online]')
samvada output relay                # over ssh: the terminal you sit at speaks, not this computer (see below);
                                    #   samvada output inline: this computer again (the default)
samvada term ssh myserver           # on the computer you sit at: ssh as usual, and it speaks what the server relays
samvada profile use system          # the computer's own voices (macOS, Windows; Linux with espeak-ng): no download
samvada presence phone              # a chat bridge says: the owner just wrote from the phone
samvada voices pick                 # choose each language's voice: a screen in the terminal,
                                    #   ←→ between languages, space listens, Enter chooses
                                    #   (samvada voices pick zh: one language; --plain: no screen)
samvada voices verify               # check the installed voices against their checksums
samvada voices pack en zh -o v.zip  # the installed voices in one zip, to hand on (see below)
                                    # in a py-screen (pys) window its tab shows a speaker while
                                    #   it speaks: click it to mute, click again to unmute
samvada setup                       # give Claude Code (or Codex: --agent codex) the rule: correct
                                    #   each message, speak a short summary; your own lines go in
                                    #   ~/.claude/rules/samvada.local.md, which setup never touches
samvada setup --call "Alex"         # what the agent calls you (setup asks once; none: "you");
                                    #   a name in your own rules wins over it
samvada setup --table --ipa         # for a learner: also each message in every language, IPA row
samvada setup --speak-alias         # also answer to `speak en "Hello"` (opt-in: the name is
                                    #   espeak's on some systems; another `speak` is left alone)
bin/samvada setup                   # from a standalone bundle: also puts it on PATH (Windows:
                                    #   the user PATH; else a link in ~/.local/bin); --no-path: not
```

Exit codes: `0` played, or silent by decision; `1` a language failed; `2` bad usage.

## Relay: the voice where you sit

Your agent runs on a server and you sit somewhere else. With `samvada output relay` there, Samvada plays nothing: it prints
each text to your terminal as a hidden message, which ssh carries like any output. On your own computer, connect with

    samvada term ssh myserver                    # your Samvada voices
    samvada term --voice system ssh myserver     # the computer's own voice (macOS, Windows; Linux with espeak-ng)

in the terminal you like: it runs ssh as usual, takes the messages out and speaks them, with this computer's mute, languages
and voices. Running it is your permission: anything that server prints can then speak a sentence, never run a command, so
use it for servers you trust. `samvada mute` in another window stops it. macOS, Linux, and Windows 10
and later (`samvada term ssh myserver` in Windows Terminal; Windows' own voices exist for the languages installed there).

A terminal can do the same by itself (none does yet; others ignore the message). The message:

    ESC ] 729 ; l=en:i=a1:r=1 ; <the text, UTF-8 in base64> ESC \

`l` the language, `i` an id, `r=1` "please answer", `m=1` "more pieces with this id follow" (a piece is under 640 bytes, a text
at most 2048). The answer is `ESC ] 729 ; a=r:i=a1:s=<word> ESC \`. Unknown marks are ignored; the format may still change.

**For a terminal:** take the message out of the stream before the screen reads it, only from windows or hosts the user allowed
(any file can print one), then run `samvada take <language>` with the text on stdin, never through a shell. It prints the word
for the answer at once and speaks in the background: `ok`, `mute`, `lang` (no such voice), `full` or `bad`; `samvada take
--ask [<language>]` only asks. A text taken is spoken there and never sent on. In Python, `samvada.term` has the parts:
`Filter` cuts the messages out of a stream, `Listener` answers and speaks them.

When nobody spoke, Samvada says so and why; it never changes the mode by itself. Not from Windows yet: there it only takes.

## Voice packs

Every file a pack needs is pinned in `src/samvada/voices.lock`: a commit on the
[Hugging Face Hub](https://huggingface.co) (or a URL at a commit), with its size and sha256.
`samvada voices add` takes the files from an installed `samvada-voice-<lang>` package, else
from the language's wheel on the GitHub release (pinned in `src/samvada/voice-packages.toml`),
else from the Hub's resolve URLs, resuming partial downloads, and checks every file against the
lock before putting it in place, wherever it came from (`SAMVADA_VOICE_PACKAGES=off` skips the
packages, installed or on GitHub). Nothing needs configuring; optionally
`HF_ENDPOINT` points at a mirror and `HF_TOKEN` lifts anonymous rate limits.

**Can't download, or want to fetch the files yourself?** `samvada voices add en zh --urls` (or
`SAMVADA_DOWNLOAD=urls samvada voices add en zh`) downloads nothing and prints, for each pack, the
wheel on the GitHub release and, as the other choice, each file at its pinned URL, with its size
and sha256, and how to install a missing engine. Put what you downloaded in one folder, any file
names, and run `samvada voices add en zh --from <folder>`: each file is found by its size, then its
sha256, and checked against the lock again; nothing goes to the network. A pack with a file
missing installs nothing and lists that file's URLs.

**Hand your voices to another machine or person.** `samvada voices pack en zh -o v.zip`
writes the installed packs into one zip (stored, not compressed: the models are compressed
already), with a manifest and `LICENSES.md`, the terms of each voice. On the other side,
`samvada voices add --from v.zip` installs every pack in it with no network (or name the
languages). Each plain file is checked against the lock on both sides; the folders `voices add`
unpacked from an archive (g2pW, the NLTK data) travel as they are, each file checked against the
zip's manifest. Engines never travel: each belongs to one platform and one Python, so the other
side installs its own (`samvada voices add`, or the standalone bundle offline). Passing a voice on
is redistribution: its terms below decide whether that is allowed.

| Pack | Voice | Engine | Source |
|---|---|---|---|
| en | `en_US-lessac-high` | Piper | `rhasspy/piper-voices` |
| zh | `zh_CN-xiao_ya-medium` + g2pW + BERT tokenizer | Piper | `rhasspy/piper-voices`, `rhasspy/piper-checkpoints`, `google-bert/bert-base-chinese` |
| ja | Tsukuyomi-chan | piper-plus | `ayousanz/piper-plus-tsukuyomi-chan` + NLTK data |
| fr | `fr_FR-siwis-medium` | Piper | `rhasspy/piper-voices` |

Each voice keeps its own terms, which Samvada's MIT license does not cover: en, trained on the
Lessac (Blizzard 2013) data under its research licence; zh, trained on Databaker's BZNSYP,
non-commercial use; ja, the terms of Piper Plus Tsukuyomi-chan and of its corpus, with the
credit **■Piper Plus:つくよみちゃん**; fr, SIWIS, CC-BY 4.0. `src/samvada/voices.toml` links each
one; read them on the model cards before you use or redistribute a voice.

## Where things live

| What | Where |
|---|---|
| Settings (mute, languages, online mode, sessions) | `$XDG_STATE_HOME/samvada/` |
| Voices, engines | `$XDG_DATA_HOME/samvada/{voices,engines}/` (or `$SAMVADA_VOICES`, `$SAMVADA_ENGINES`) |

## Develop

```bash
uv run pytest -q                     # fake engines, player, desktop and Hub: no audio, no network
uv run python -X warn_default_encoding -m pytest -q   # the tests' own process held to UTF-8 too
uv run python release/bundle.py <version> --test   # the standalone bundle and its offline test
```

Text is UTF-8 everywhere, whatever the locale (a Chinese Windows is cp936): every text file and
text subprocess names `encoding="utf-8"`, and every Python child gets `PYTHONUTF8=1`. Each child
a test starts treats an `EncodingWarning` as an error.

## License

MIT, see [LICENSE](LICENSE). The voices are not part of this package; they are downloaded
from their own repositories under their own licenses.
