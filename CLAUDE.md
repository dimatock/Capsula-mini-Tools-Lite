# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Host-side Python tool (Linux, Windows 10) that backs up, patches and reflashes the VK Capsula Mini speaker (Amlogic A113X) over USB, plus the payload it installs: prebuilt AArch64 binaries, init scripts and a MicroPython voice assistant that replaces the stock one.

Two different runtimes live in one tree:

- `core/` runs on the PC under CPython 3.9+, except `core/bins` and `core/stubs`.
- `core/bins/` and `core/stubs/` are shipped to the speaker. `core/bins/micro_p_libs/` runs there under MicroPython.

User docs (`README.md`, `STEPS.md`, `NOWIFI.md`), UI strings and existing comments are in Russian. Commit subjects are English, `area: summary` (`tui:`, `patches:`, `docs:`, `micro_p_libs:`).

## Commands

Run from the repo root. There is no linter, build step or CI.

```sh
# Environment (the launcher does the same, but interactively)
python3 -m venv _venv && _venv/bin/python -m pip install -r requirements.txt

# All tests: plain unittest, no hardware or network
_venv/bin/python -m unittest discover -s core/tests

# One file, one class, one test
_venv/bin/python core/tests/test_tui.py
_venv/bin/python core/tests/test_fwpatch_patches.py MPLibs
_venv/bin/python core/tests/test_agent_dialog.py DialogTest.test_wake_word_does_not_interrupt_speech

# Interactive menu (takes no arguments)
./Capsula-Tools-Lite.sh

# The same tools with flags; patch flags are listed by --help
_venv/bin/python core/backup_lite.py --help
_venv/bin/python core/fw_patch_lite.py --help
_venv/bin/python core/write_lite.py --help

# Payload manifest check; may already be stale, compare with a clean checkout
(cd core/bins/micro_p_libs && sha256sum -c SHA256SUMS | grep -v ': OK$')
```

Without `pyusb` only `test_fw_io.py` fails. The tools import `usb` and `ubireader` lazily, so a successful import does not prove the dependencies are installed.

**`write_lite.py` and `python -m fw_io write` write the speaker's NAND: never run them unless asked.** `fw_io write` has no partition allow-list and no confirmation. `write_lite.py` answers retry prompts with "yes" on EOF, but its final write confirmation and volume-mismatch override abort on EOF.

## Host tool

Flow: backup (`backup/parts`) → patch (`patched/parts`) → write. The TUI (`core/tui`) calls the three `*_lite.py` tools in process through `main(argv)`. They must return an int exit code and turn expected errors into non-zero returns, because an exception crashes the menu. `app.py` holds menus, `actions.py` is the only layer that touches the tools.

- **`status.txt`** in each parts folder is the contract between the tools: `active_slot`, `<part>.file`, and `<part>.<KEY>` patch states.
- **Image names carry the target.** `<part>.<KEY>-<KEY>.bin`: the TUI flashes the partition named before the first dot; the CLI uses `--part`.
- **Slots.** Patches name the logical part `system`, which `active_slot` maps to `system_a` or `system_b`. A missing or unknown slot falls back to `system_b` (the CLI does not warn). The UBI volume check cannot tell the two slots apart.
- **Not cumulative in the TUI.** Each build starts from `backup/parts` and replaces `patched/parts` (the old folder is zipped) with only the partitions changed in that run.
- **Staging.** Backup and patching write to a `*_bad` folder and swap it in on success, so a failure keeps the previous set. Patching with `--out` equal to `--src` skips this.
- **Build pipeline** (`core/fwpatch/build.py`): UBI image → tar via vendored `core/ubitar` (subprocess) → edit in memory with `TarTree` → `mkfs.ubifs_tar` → ubinize → re-read and compare. The image keeps its original size, so an oversized payload fails only at the pack step.
- **Partition facts are duplicated**; change together: `fw_io/parts.py`, `common/sizes.py`, `common/ubi_check.py`, `fwpatch/checks.py`, the partition sets in `backup_lite.py` and `write_lite.py`, `IMAGE_PARTS` in `tui/actions.py`.

## Patches (`core/fwpatch/patches`)

One module per patch. The registry in `__init__.py` generates CLI flags, menu items, status keys and image names. `patches/README.md` describes the contract but is outdated, follow the code:

- `PART` is `"system"` or `"data"`, not `"system_b"`.
- Import the module and add it to `MODULES`, not `REGISTRY`, in `__init__.py`. The root `README.md` wrongly says modules are discovered automatically.
- The template's `ORDER = 70` is already taken by `vkkill`.

Also:

- `KEY` (status, file names), `FLAG` (CLI) and `TITLE` (menu) can all differ. `KEY` is a persisted format, do not rename it.
- State `on` means "patch applied" for toggles (`vkvoice=on` means VK-Voice autostart is disabled), but "original binary still present" for `KIND = "kill"`.
- `ORDER` sets the menu numbers that `STEPS.md` tells users to type.
- A new patch also needs its state added to the dicts in `test_fwpatch_status.py`; a new kill patch also changes the `KILLS` assertion in `test_fwpatch_patches.py`.
- For patches that ship assets, `detect()` compares SHA-256 with the current file, so editing `core/bins` makes older images report `off`. `agentcfg` is the exception: it only checks that files exist.
- Init scripts go into the system partition, not the overlay: `rcS` lists `S??*` before the overlay is mounted.
- `agentcfg` only creates missing files in `/home`; changed templates never reach configured speakers.
- `core/bins/config/example.env` is tracked, and `STEPS.md` tells users to put real keys into it. Check it before committing.

## Speaker payload (`core/bins/micro_p_libs`)

Three supervised processes, started by `core/bins/S97micro_player.sh`, `S98micro_ui.sh` and `S99micro_agent.sh` (copies of one supervisor, fix bugs in all three):

- `micro_agent`: wake word → ASR → LLM → TTS, buttons, radio catalog. The only client of the other two.
- `micro_ui`: display and ring, text datagrams on UDP `127.0.0.1:8766`.
- `micro_player`: audio streams by URL, UDP `127.0.0.1:8767`; knows nothing about stations.

`micro_hal` is the hardware layer: `lib_*` (logic) may import `hal_*` (devices), never the reverse. Display, ring and buttons are locked to one owner process, so the agent must drive the display through `micro_ui`, not `hal_display`. `micro_server` is not started by anything. `micro_ctl` serves the `capsulactl` installer on port 8090 without a password, so it must never expose audio or control; the agent starts it before opening audio or sockets, because the server outlives the agent and would hold inherited descriptors.

**Agent.** A single cooperative loop without threads; ASR, LLM calls and TTS synthesis block it.

- `core/state.py` is pure logic: events in, command dicts out. A new state command needs a transition and a handler in `Agent.attach`; without a handler it is silently skipped.
- Recognized text is matched in order: cancel phrases, `commands/` registry, radio phrases, then the LLM. Direct commands match whole words or word stems and skip phrases that start like a question (`intent.is_question`); add both kinds of examples to `test_agent_commands.py`.
- LLM tools are `(OpenAI schema, handler)` pairs collected in `build_llm_options` (see `micro_weather`). They work only with `engine=openai`. Handlers should return a non-empty string.
- With `[llm] stream=true` the answer is spoken phrase by phrase: `reply.py` pulls text from the generator in `Agent._feed_reply`, `modules/tts.py` queues the phrases. Whatever ends the answer must go through `_drop_reply`, otherwise the connection stays open.
- A new setting goes into `DEFAULTS` and the validation tables in `settings.py`, the code that reads it (mostly `agent.py`, for radio and player `modules/radio.py`), and `core/bins/config/a_settings.ini`.
- The system prompt is limited to 2000 characters including the age-limit prefix and assistant-name suffix; `build_llm` reduces the file's limit to make room for them. The date and time line (`clock_text`) is added per request on top of the limit.
- «Моя волна» (`modules/wave.py` over `micro_yawave`) plays tracks through `RadioModule` as stations with `track: True`; it is active only while `radio.station` is its own track, so anything that stops or replaces the station ends it.
- A new UI mode goes into `MODES` in both `micro_ui/ring.py` and `micro_agent/modules/ui_client.py`, and into `micro_ui/core.py` as persistent or transient. A transient mode also needs `MODE_LEASE_MS` and a face in `MODE_FACES`, otherwise it fails or freezes; no test covers this.
- Russian error texts in `micro_player` are parsed by `micro_agent/modules/radio.py`; do not reword them.

**Keep it running on both interpreters.** Host tests import this code under CPython, so import `micro_hal` and `ffi` lazily and keep dependencies injectable. Host tests do not catch MicroPython differences: `str.lower()` ignores Cyrillic (use `intent.normalize`), `strip("—")` with non-ASCII characters cuts single bytes and corrupts Cyrillic words, `del` on a bytearray slice fails, `os.getpid` and `os.environ` are missing, UDP bind needs an address from `getaddrinfo`. The `.so` files are prebuilt; their C sources are not in this repo.

Shell code for the speaker has BusyBox 1.35 without `setsid`, `sed`, `awk` and `timeout`. Background processes ignore the end of a session with `trap '' HUP INT`; never ignore `TERM`, the supervisors stop services with it.

**When changing a package:**

1. The `mplibs` patch ships every file in this tree except `SHA256SUMS` and bytecode, so leave no stray files.
2. Update `SHA256SUMS` by hand; no script or test checks it, and `sha256sum -c` does not report unlisted files.
3. If the package has a version, bump it in its `__init__.py`, its `README.md` and the table in `micro_p_libs/README.md`.
