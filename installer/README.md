# GeezFlow installer

## For users

Download **`GeezFlowSetup.exe`** from the
[Releases page](https://github.com/eshetudessalegn3-dev/geezflow/releases),
double-click it, and follow the wizard. That is the whole install:
no Python, no Command Prompt, no extra steps. The installer puts
GeezFlow in `C:\Program Files\GeezFlow`, adds a Start Menu entry
(and a desktop icon if you tick the box), and offers to run
GeezFlow when it finishes. Speech models are NOT in the
installer — download one inside the app from **AI Models**
(Shook Tiny, Amharic, is recommended; see `docs/phase5.md`).

To uninstall: Windows Settings → Apps → GeezFlow → Uninstall
(or the Start Menu "Uninstall GeezFlow" entry).

## For developers — how the installer is built

The installer is built by GitHub Actions on `windows-latest`
(`.github/workflows/build-windows.yml`); it is never built on a
developer's machine, because Inno Setup is Windows-only and this
project is developed on Linux.

1. **PyInstaller** (pinned `pyinstaller==6.22.3`, a build tool —
   not in `requirements.txt`) builds the app from `geezflow.spec`
   into a one-folder bundle, `dist/GeezFlow/GeezFlow.exe`.
2. **Inno Setup 6** (installed in CI via Chocolatey, pinned
   `innosetup --version 6.7.1` — see the workflow for why
   Chocolatey and not a third-party action) compiles
   `installer/geezflow.iss` into `installer/output/GeezFlowSetup.exe`.
3. Every run uploads `GeezFlowSetup.exe` and the raw `dist/GeezFlow`
   folder as workflow artifacts. On a `v*` tag, the workflow also
   creates a GitHub Release with the setup.exe attached.

### Cutting a release

1. Bump the version in **one place**: `app/_version.py`.
   Then bump the matching `#define MyAppVersion` line in
   `installer/geezflow.iss` to the same string — the packaging
   test (`tests/test_packaging_phase9.py`) fails if they drift.
2. Commit and push to `main`. Check the "GeezFlow Windows build"
   run on GitHub: tests, the PyInstaller build and the Inno
   compile must all pass (see `docs/phase9.md` §6 for what the
   first run has to prove).
3. Tag the release and push the tag:
   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```
   The workflow then creates the GitHub Release with
   `GeezFlowSetup.exe` attached. Verify the release has the file
   before announcing it.

### Validating the packaging on Linux (what you CAN check here)

There is no Wine on the Linux build machine, so no Windows
executable can be built or run here. What is validated here:

- `pyinstaller geezflow.spec` builds a working **Linux** binary
  from the same spec (in a scratch venv) — this validates the
  spec's entry point, data files and hidden imports, NOT Windows
  behaviour. See `docs/phase9.md` §3 for the measured result.
- The `.iss` is checked structurally (required sections, every
  `Source` path is a path the CI build produces) by
  `tests/test_packaging_phase9.py`.
- The workflow YAML is parsed and its jobs/steps asserted by the
  same test file.

The CI run on `windows-latest` is the real validation of the
Windows installer. Do not claim a Windows installer works until
that run is green and the setup.exe has been installed on a real
Windows machine.
