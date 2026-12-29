# What's new

`samvada update` shows the bold start of each point of the releases after yours.

## Unreleased

## 20261229.3

- **`samvada term ssh myserver` on Windows** (10 and later, x64 and ARM64): the same command, in Windows Terminal or any
  console. Tested on Windows 11, Server 2022 and Server 2025; on Windows 10 not yet.
- **The system voice on Windows**: `samvada term --voice system`, `samvada profile use system`. Windows has voices only for
  the languages installed there; for the others Samvada says so, and how to add one.

## 20261229.2

- **`samvada term ssh myserver`: any terminal speaks now.** It runs ssh (or any command) as usual and has this computer
  say what the server's Samvada relays (`samvada output relay` there). Your mute, languages and voices count; the message
  itself never shows. macOS and Linux; not on Windows yet.
- **The computer's own voice**: `samvada term --voice system`, or `samvada profile use system` for everything. Nothing to
  download and no model in memory; it sounds plainer. macOS as it is; Linux with `espeak-ng` installed. You choose it:
  Samvada never switches to it or away from it by itself.
- For programs that have the bytes themselves: `samvada.term.Filter` and `Listener`.

## 20261229.1

- **Relay mode: the voice comes out where you sit**, not on the server your agent runs on. `samvada output relay` sends
  each text to your terminal as a small hidden message, through ssh; `samvada output inline` (the default) speaks on this
  computer, as before. It never changes by itself, `samvada status` names it, and when nobody spoke Samvada says so.
  The terminal must understand the message, and no released one does yet: this is Samvada's half of it.
- **`samvada take`: for terminals that want to speak.** It takes a text on stdin, answers with one word (`ok`, `mute`,
  `lang`, `full`, `bad`) and speaks it on this computer, in turn, with your mute, languages and voices.

## 20261225.3

- **The voices stay loaded**: a shared engine leaves the memory by itself only when nobody spoke for 10 minutes and the
  computer is short of memory (less than 3 GB available); before, it left after 2 minutes, whatever the memory.
  `SAMVADA_WARM_IDLE` and `SAMVADA_WARM_FREE_MB` change the two numbers, `samvada engines stop` unloads them now.
- An engine that has grown too big loads itself afresh right after a sentence, so the next one does not wait for it.

## 20261225.1

- **A source folder says which Samvada it is**: `samvada version`, `doctor` and `update` show the release it holds and
  its commit, such as `20261224.5+dev.cbcc52b`, newer than that release, not `0.1.0`. `doctor` names a package the source
  needs since the install was made, and `update` no longer asks for a pull when the source holds the newest release.
- **A release carries the commit it was made from**: `samvada --version` and `doctor` show it. A source folder is
  compared with a release by history: it is newer when the release's commit is one of its ancestors.
- **Newer parts for the Kokoro engine** (pypinyin 0.56 and others); the voices sound the same. `samvada voices add en`
  brings them to an engine you have.

## 20261224.5

- **Many sessions that speak at once no longer fill the memory**: only one voice model is loaded at a time. A call that
  needs a model of its own (`SAMVADA_WARM=off`, or no shared engine) waits for its turn; when that does not come within
  two minutes it says so and stays silent, without loading anything. Before, each call loaded its own, up to 1 GB.
- The shared engines leave the memory after 2 minutes without a sentence, not 10 (`SAMVADA_WARM_IDLE` changes it).
- **The shared voice engines take turns to speak**: an engine needs far more memory while it speaks than at rest, and the
  English and the Chinese one no longer do it at the same moment.
- `samvada engines` only looks: it no longer keeps an idle engine in memory.

## 20261224.3

- **`samvada update` gets through on a slow or broken line**: a download that was cut off goes on where it stopped, and
  all of it is fetched first. Only then is the old version replaced, offline, in about a second. Ctrl+C stops the update
  as long as nothing is changed. This helps from the next update on: the one to this version is still done by the one
  you have.

## 20261224.2

- **`samvada update` installs a newer release, after you say yes**: it shows what is new, checks the file's SHA-256 and
  its signature (PyPI's attestation: built by this project's own release workflow), and puts the old version back by
  itself when the new one does not start. `--check` only looks, `--back` goes one step back without a network. For a
  `uv tool install` on Linux and macOS; installed another way (pip, pipx, the standalone bundle, a source folder) or on
  Windows, it says what to run and touches nothing.
- **An automatic look for updates, off by default**: `samvada update --auto-check on` looks once a day after a command
  at a terminal, and says it in one line; never in a pipe, a script, an agent's call or CI, and it never installs by
  itself. No update check happens unless you turn it on or run `samvada update`.

## 20261222.1

- **The tab of the pys window that speaks shows a speaker**: a click on it mutes that session, another click unmutes. A
  mute, typed or clicked, now also stops the sentence being spoken (on Windows at the next clip).
