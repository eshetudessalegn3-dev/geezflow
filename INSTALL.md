# GeezFlow — Installer Guide

**GeezFlow** is a free, open-source Windows app for Amharic typing, voice typing and transcription. This guide is the whole install: no Python, no Command Prompt, no extra steps.

## What you need

- Windows 10 or Windows 11 (64-bit)
- About 350 MB of free disk space (the installer is roughly 200–350 MB)
- Internet, once, to download a speech model inside the app (the installer itself does not include speech models)

## Install it

1. Go to the **Releases page**: https://github.com/eshetudessalegn3-dev/geezflow/releases
2. Download **`GeezFlowSetup.exe`** from the latest release.
3. Double-click `GeezFlowSetup.exe`.
4. If Windows shows **"Windows protected your PC"**, that is only because the installer is not code-signed yet. Click **More info**, then **Run anyway**.
5. Follow the wizard:
   - It installs to `C:\Program Files\GeezFlow`.
   - Tick the box if you want a desktop icon.
   - At the end, leave the box ticked to run GeezFlow straight away.
6. Done. GeezFlow opens, and you will find it in the Start Menu from now on.

## First run — download a speech model

Voice typing and transcription need a speech model, and models are **not** in the installer. They are free and downloaded only when you ask:

1. In GeezFlow, open **AI Models**.
2. Download **Shook Tiny** (Amharic, recommended).
3. Wait for the download to finish. After that, voice typing and transcription work offline.

## How to type Amharic

- Open **Quick Typing** and type the way the sounds come out: `selam` gives ሰላም, `LE` gives ለ, `LIE` gives ሌ.
- Press **Ctrl+Alt+A** to switch between Amharic and English.
- The on-screen keyboard (docked or floating) types into the editor the same way.

For system-wide typing in Word, Notepad or Chrome, install free **Keyman for Windows** and import the GeezFlow keyboard (`keyboard_layouts/amharic/geezflow.kmn` in this repository).

## Uninstall it

Windows **Settings → Apps → GeezFlow → Uninstall** (or the **Uninstall GeezFlow** entry in the Start Menu).

## If something goes wrong

- **No release on the Releases page yet?** The first release is built automatically after the code is tagged. Check the page again after the release is announced.
- **Installer blocked?** See step 4 above (More info → Run anyway).
- **Voice typing hears nothing?** Check the microphone is selected in Voice Typing, and that a model is downloaded in AI Models.
- **A word comes out wrong?** Type it slowly and watch the pending syllable underlined in the editor; Backspace steps back through it.

## For developers

How the installer is built, and how to cut a release, is in `installer/README.md`. The packaging checklist the first Windows CI run has to prove is in `docs/phase9.md` §6.
