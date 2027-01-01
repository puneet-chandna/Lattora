# Lattora distribution

The public version comes from the direct project version in `pom.xml`. CLI,
engine manifest, archive names and release manifests use it. A few documents repeat it, so
change it with `python3 scripts/release_version.py set X.Y.Z` and describe the release in
[CHANGELOG.md](CHANGELOG.md). A test fails if they disagree. Protocol and output
schema versions remain independent. Internal Java packages and the existing
GitHub repository are retained.

## Build an archive

From a clean, reviewed checkout on a supported native machine, using
**Python 3.14.8** for packaging (including its standard Zstandard reader).
Source development still supports Python 3.11+. Create source setup with
Python 3.14.8 so the commands below use that interpreter. If this is the portable Python from `packaging/runtimes.json`, skip `--setup`, because a test of the packager cannot link its
copy in `.cloudsim/venv`: install the packages into that Python with `python3 -m pip install --require-hashes --only-binary=:all: -r packaging/requirements-ui.lock`, and use `python3` below.

```sh
./lattora.sh --setup
./lattora.sh --test --plain
.cloudsim/venv/bin/python -B scripts/build_lattora.py --target linux-x86_64
.cloudsim/venv/bin/python -B scripts/accept_lattora.py \
  --archive target/distribution/lattora-2.15.1-linux-x86_64.tar.gz \
  --report target/distribution/acceptance-linux-x86_64.json
```

Use `linux-arm64` or `macos-arm64` on the matching native machine. The packager
requires the full matching Java/Python verification receipt, unchanged source
inventory, revision, engine version and JAR hash. `--allow-dirty` permits local
diagnostic bundles, which release assembly rejects. This is useful to review
uncommitted implementation; it is not a release acceptance shortcut.

`packaging/runtimes.json` pins portable CPython 3.14.8 and Temurin JRE
21.0.12.1+1 by download URL and SHA-256 for each target. Python is an ordinary
executable so validators and supervised workers use the same pinned interpreter.
Textual 8.2.8 and its complete transitive closure are pinned with wheel hashes in
`packaging/requirements-ui.lock`. Runtime links are materialized as files so the
bootstrap can reject all archive links and special files before extraction.
Dependency notices ship in the runtime trees, the full portable-Python native
license inventory, Python distribution metadata,
`licenses/engine` and the JAR. See the project license, dependency inventory and [matching source materials](SOURCES.md).
The manifest records every runtime, script, resource and engine hash.

Options include `--runtime-cache DIRECTORY` for verified runtime downloads,
`--wheelhouse DIRECTORY` for an offline wheel source, and `--output-dir DIRECTORY`.
Experiments after installation do not need these caches or network access.

## Acceptance and release

`lattora-packages.yml` builds on native Ubuntu x86-64, Ubuntu ARM64 and Apple
Silicon macOS runners. Each job verifies the full source suite, builds the actual
archive and accepts it with a fresh home and no system Python, Java, Git or
Maven on the app PATH. Acceptance covers all frozen profiles, bounded Stress,
independent validation, arbitrary and spaced paths, central/explicit outputs,
installation reruns, TUI resizing/navigation with a real worker, cancellation,
RSS monitoring, and management failure fixtures. Update fixtures use diagnostic
versions derived from the actual archive; they never contact or publish a stable
release. Logs identify which checks use fixtures.

Reports bind their platform, version, source revision and status to the archive's
SHA-256. All three reports must pass before `build_lattora.py --release-metadata`
can generate `install.sh`, `release.json` and `SHA256SUMS`. A tag must match the
POM version.

To release, merge the version change, then push the tag `vX.Y.Z` of that commit. The release
workflow creates a **draft** GitHub release with the changelog text, builds and accepts the
three archives, and adds them and the installer to the draft. It refuses to change a published
release, and a person publishes the draft. If a job fails for a reason outside the code, start the workflow by hand
with the same tag. The archives do not use workflow artifact storage.

Review the three reports, archive hashes, licenses and draft assets before launch
approval. Project source uses MIT; bundled dependencies retain their own licenses,
The combined engine uses GPL-3.0. Release assembly includes a checksum-pinned
corresponding-source archive alongside the binaries, including dependency
sources and runtime build materials; [SOURCES.md](SOURCES.md) explains access.

Publishing the approved draft activates the public `releases/latest`
installer. Native CI results are required; cross-platform fixture tests on Linux
are not evidence of native ARM or macOS execution.

## Installer options

The public bootstrap requires Bash, curl, tar, awk and `sha256sum` or `shasum`.
Once the stable release is published, choose a pinned version or leave shell
configuration untouched by passing options after `bash -s --`:

```sh
curl -fsSL https://github.com/puneet-chandna/Lattora/releases/latest/download/install.sh | bash -s -- --version 2.15.1
curl -fsSL https://github.com/puneet-chandna/Lattora/releases/latest/download/install.sh | bash -s -- --no-modify-path
curl -fsSL https://github.com/puneet-chandna/Lattora/releases/latest/download/install.sh | bash -s -- --no-agent-skill
```

In a terminal the bootstrap shows the download as a moving picture; for plain steps
and a progress bar, end the command with `| LATTORA_MOTION=off bash`. Small windows and
`NO_COLOR` get the plain steps too. Without a terminal curl reports as usual. The colours can
be read on a light and on a dark background; `LATTORA_THEME=light` or `dark` chooses the best ones.
The picture only watches: if it cannot go on, the installation does. The screen of an
update belongs to the version that is installed before it, so a new look appears one
update later.

For an unpublished candidate, extract the verified archive and run its launcher
from that directory:

```sh
./bin/lattora _install
```

This stages the bundle under the versioned installation root, performs its
health check and prints activation instructions. Local candidate installation
does not publish a release or activate the public bootstrap URL.

## The skill for AI agents

The installed app writes one short file for each AI agent that has a folder on
the computer: `~/.claude/skills/lattora-vm-placement/SKILL.md` for Claude Code
(or in `CLAUDE_CONFIG_DIR`) and `~/.agents/skills/lattora-vm-placement/SKILL.md`
for Codex. It says when to use Lattora and to run `lattora agent` first.

- Updates and rollbacks keep the file equal to the active version. After an update
  by a version before this feature (2.5.1 or older), the first command of the new
  version writes it, also `lattora agent` or `lattora --help`. Only `--version`,
  `completion`, `update`, `rollback` and `uninstall` do not.
- A file that you changed or wrote yourself is never replaced or removed.
- If `~/.claude`, `~/.agents` or their `skills` folder is a symbolic link, the file is
  not written by itself. Run `lattora agent install` once; then updates keep it too.
  A link at the skill's own folder or file is never followed.
- `lattora agent remove` deletes the unchanged files and remembers it;
  `lattora agent install` turns them on again. A file that you deleted stays deleted.
- `--no-agent-skill`, or `LATTORA_NO_AGENT_SKILL=1` in the environment, installs without it.
- `lattora uninstall` removes the unchanged files and lists them.
- If the file cannot be written, everything else works as usual.

Lattora remembers what it wrote in `agent-skills.json` next to its settings. A
source checkout writes no skill.

## Installation and recovery

The installer stages and health-checks a version, then writes an immutable
activation record containing the version and rollback history. Replacing the
`current` symlink commits both together, so an abruptly killed operation cannot
activate a version without its rollback history. Management operations share a
filesystem lock. An update moves the unpacked files into place and checks them again
there. A killed update or installation can leave a download folder (`.download-*`) or
a staging folder (`versions/.staging-*`). The next `lattora update` removes these
folders, also when there is no new version; `lattora update --check` does not.

After an update or an installation Lattora keeps the active version and the one that
`lattora rollback` goes back to. It removes older versions, about 390 MB each, and
says how much space is free again. A version that is still in use, by an open window
or a working run in the background, stays until a later update. An update that fails
removes nothing. Results, settings and logs are never touched. Lattora removes only a
version that was active here and still has exactly the files that it installed (of the
few files over 1 MB only the size counts). If you added or changed a file there, the
folder stays and Lattora names it. If the version for
`lattora rollback` is missing or not as it was installed, nothing is removed.

App sessions hold a shared session lock so uninstall cannot remove a running
release. Rollback verifies the previously active version
before activation. Integrity failures reject experiments before Java execution.
Release verification records never claim local tests ran in an installed
experiment.

Data locations and commands are documented in the [README](README.md#reference).
Linux cache uses `${XDG_CACHE_HOME:-~/.cache}/lattora`; macOS cache uses
`~/Library/Caches/lattora/`. Linux settings and results respect their XDG locations;
macOS stores both under `~/Library/Application Support/lattora/`.
The command is exposed through `~/.local/bin/lattora`. The installation root
stays under `~/.local/share/lattora` even if Linux XDG data locations differ;
experiment/configuration/cache locations respect XDG. Uninstall removes only
managed app versions, its command and activation state. It preserves experiments,
settings and the marked PATH block. Reinstalling is safe and idempotent. A damaged
same-version directory is preserved and rejected; restore it from a trusted
archive before activating it, or activate another retained healthy version.

### Requirements

Lattora needs Linux with glibc on x86-64 or ARM64, or macOS on Apple Silicon, and at least 3 GiB of usable memory.
A larger Java heap needs more. After the installation, `lattora doctor` checks your computer.
On Windows it runs in WSL 2, with the Linux package: [how to set it up](README.md#on-windows). There is no package for Windows itself.

Linux packages require glibc and the existing readable `/proc` and
cgroup-v2 memory view. macOS requires a native ARM64 terminal. Memory preflight,
heap limits and scientific claims are unchanged. macOS memory checks exclude
compressed pages and swap. Large Stress still requires appropriate memory and
time; packaging does not alter its feasibility or interpretation.
