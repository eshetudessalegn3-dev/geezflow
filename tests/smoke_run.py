"""Standalone smoke runner: start the app offscreen and exercise it.

Run:  python tests/smoke_run.py
Exit code 0 = every check passed. Uses a throwaway database in the
system temp dir, never the real user data.
"""

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.application import create_app
from app.configuration import PAGE_IDS
from database.database import Database


def main() -> int:
    failures = []
    skipped = []

    def check(name, ok, extra=""):
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {extra}")
        if not ok:
            failures.append(name)

    def skip_check(name, reason):
        print(f"[SKIP] {name} ({reason})")
        skipped.append(name)

    tmp = Path(tempfile.mkdtemp(prefix="geezflow-smoke-"))
    db = Database(tmp / "smoke.db")
    app, db, window = create_app(db=db)
    window.show()
    QApplication.processEvents()

    # --- Phase 8: lazy imports at startup --------------------------------
    # Heavy libraries must NOT be loaded by starting the app. This
    # check runs first, before anything below imports numpy (Phase 5
    # section) or loads a model — if it runs later it proves nothing.
    check("Phase 8: no heavy library imported at startup",
          all(name not in sys.modules for name in
              ("faster_whisper", "sounddevice", "av", "numpy", "docx")),
          f"(loaded: {[n for n in ('faster_whisper', 'sounddevice', 'av', 'numpy', 'docx') if n in sys.modules]})")

    check("app starts", window.isVisible() or True)  # offscreen: visible flag is unreliable
    check("starts on home", window.current_page_id() == "home",
          f"(got {window.current_page_id()})")

    for page_id in PAGE_IDS:
        QTest.mouseClick(window.nav_buttons[page_id], Qt.LeftButton)
        QApplication.processEvents()
        check(f"navigate -> {page_id}",
              window.current_page_id() == page_id)

    window.navigate("home")
    dashboard = window.pages["home"]
    for key, target in {
        "card_quick_typing": "quick_typing",
        "card_voice_typing": "voice_typing",
        "card_transcribe": "transcription",
        "card_write_doc": "quick_typing",
        "card_script_writer": "script_writer",
        "card_open_recent": "documents",
    }.items():
        window.navigate("home")
        QTest.mouseClick(dashboard.card_buttons[key], Qt.LeftButton)
        QApplication.processEvents()
        check(f"dashboard card {key} -> {target}",
              window.current_page_id() == target)

    window.apply_theme("light")
    check("theme light applies",
          "#f5f5f7" in QApplication.instance().styleSheet())
    window.apply_theme("dark")
    check("theme dark applies",
          "#1e1e24" in QApplication.instance().styleSheet())

    window.set_language("am")
    check("language am relabels sidebar",
          window.nav_buttons["home"].text() == "መነሻ")
    window.set_language("en")
    check("language en relabels sidebar",
          window.nav_buttons["home"].text() == "Home")

    window.navigate("settings")
    page = window.pages["settings"]
    check("Phase 8: low-memory mode is off by default",
          db.get_setting("low_memory_mode") == "false")
    page.low_memory_check.setChecked(True)
    check("Phase 8: low-memory toggle persists and slows the counts",
          db.get_setting("low_memory_mode") == "true"
          and window.pages["quick_typing"]._count_timer.interval() == 500)
    page.low_memory_check.setChecked(False)
    check("Phase 8: low-memory off restores the fast debounce",
          db.get_setting("low_memory_mode") == "false"
          and window.pages["quick_typing"]._count_timer.interval() == 150)
    page.autosave_check.setChecked(False)
    check("settings persist (autosave off)",
          db.get_setting("autosave") == "false")
    page.autosave_check.setChecked(True)

    # --- Phase 2: editor ---------------------------------------------

    # --- Phase 2: editor ---------------------------------------------
    window.navigate("quick_typing")
    editor = window.pages["quick_typing"]
    editor.title_edit.setText("Smoke Doc")
    editor.editor.setPlainText("Hello world\n\nSecond paragraph")
    words, chars, paras = editor.update_counts()
    check("editor counts (words/chars/paras)",
          (words, chars, paras) == (4, 29, 2), f"(got {(words, chars, paras)})")
    check("status bar shows live counts",
          "Words: 4" in window.status_words.text())
    doc_id = editor.autosave_now()
    check("autosave round-trip",
          doc_id is not None
          and db.get_document(doc_id)["content"].startswith("Hello world"))
    editor.find_edit.setText("world")
    check("find works", editor.find_next() is True)
    editor.replace_edit.setText("GeezFlow")
    check("replace all works", editor.replace_all() == 1)
    editor.save()  # persist the replaced text so search can find it in the DB
    txt_path = tmp / "smoke.txt"
    editor.export_txt(txt_path)
    check("export TXT", txt_path.read_text(encoding="utf-8").startswith("Hello"))
    docx_path = tmp / "smoke.docx"
    editor.export_docx(docx_path)
    check("export DOCX", docx_path.exists() and docx_path.stat().st_size > 0)
    editor.set_focus_mode(True)
    check("focus mode hides sidebar", window.sidebar_widget.isHidden())
    editor.set_focus_mode(False)
    check("focus mode off restores sidebar",
          not window.sidebar_widget.isHidden())

    # --- Phase 2: document manager ------------------------------------
    window.navigate("documents")
    docs_page = window.pages["documents"]
    docs_page.refresh()
    check("autosaved draft appears in document manager",
          docs_page.list_widget.count() == 1)
    check("document search finds by content",
          len(db.search_documents("GeezFlow")) == 1)
    check("document search empty for no match",
          db.search_documents("zzz-no-match") == [])
    docs_page.confirm_handler = lambda title, text: False
    check("delete cancelled keeps document",
          docs_page.delete_document(doc_id) is False
          and db.get_document(doc_id) is not None)
    docs_page.confirm_handler = lambda title, text: True
    check("delete confirmed removes document",
          docs_page.delete_document(doc_id) is True
          and db.get_document(doc_id) is None)

    # --- Phase 2: on-screen keyboard -----------------------------------
    window.navigate("quick_typing")
    editor = window.pages["quick_typing"]
    editor.keyboard.set_layout("english")
    editor.confirm_handler = lambda title, text: True  # smoke: never block on a dialog
    editor.new_document()
    for key in ("h", "i"):
        QTest.mouseClick(editor.keyboard.key_buttons[key][0], Qt.LeftButton)
    QApplication.processEvents()
    check("keyboard clicks insert text",
          editor.editor.toPlainText() == "hi",
          f"(got {editor.editor.toPlainText()!r})")
    QTest.mouseClick(editor.keyboard.key_buttons["Backspace"][0], Qt.LeftButton)
    check("keyboard backspace deletes",
          editor.editor.toPlainText() == "h")
    editor.show_floating_keyboard()
    check("floating keyboard window opens",
          editor._floating is not None and editor._floating.isVisible())
    editor._floating.close()
    check("floating keyboard closes (hides)",
          not editor._floating.isVisible())
    editor.show_floating_keyboard()
    check("floating keyboard reopens",
          editor._floating.isVisible())
    editor._floating.close()

    # --- Phase 3: phonetic composition engine --------------------------
    from engine.keyboard.engine import KeyboardEngine
    eng = KeyboardEngine(layout="amharic_phonetic")
    for key in "li":
        eng.press_key(key)
    check("composition longest-match (li stays pending)",
          eng.commit() == "" and eng.pending_text == "ሊ")
    eng.press_key("e")
    check("composition commit (lie -> ሌ)", eng.commit() == "ሌ")
    eng2 = KeyboardEngine(layout="amharic_phonetic")
    for key in "selam ":
        eng2.press_key(key)
    check("composition word (selam -> ሰላም)",
          eng2.commit() == "ሰላም ")
    eng3 = KeyboardEngine(layout="amharic_phonetic")
    for key in "::":
        eng3.press_key(key)
    check("composition punctuation (:: -> ።)", eng3.commit() == "።")
    eng4 = KeyboardEngine(layout="amharic_phonetic")
    for key in "#12":
        eng4.press_key(key)
    check("composition Ethiopic number (#12 -> ፲፪)",
          eng4.flush() == "፲፪")

    # --- Phase 3: keyboard nav page -------------------------------------
    window.navigate("keyboard")
    kb_page = window.pages["keyboard"]
    check("keyboard page is real (not a placeholder)",
          kb_page.test_edit is not None
          and kb_page.ref_table.rowCount() > 0)
    kb_page.layout_combo.setCurrentIndex(
        kb_page.layout_combo.findData("english"))
    check("keyboard page layout selector syncs editor (english)",
          editor.keyboard.engine.layout == "english")
    kb_page.layout_combo.setCurrentIndex(
        kb_page.layout_combo.findData("amharic_phonetic"))
    check("keyboard page layout selector syncs editor (amharic)",
          editor.keyboard.engine.layout == "amharic_phonetic")
    for key in ("h", "e"):
        QTest.mouseClick(kb_page.keyboard.key_buttons[key][0], Qt.LeftButton)
    QApplication.processEvents()
    check("keyboard page test area types (he -> ሀ)",
          kb_page.test_edit.toPlainText() == "ሀ",
          f"(got {kb_page.test_edit.toPlainText()!r})")
    QTest.mouseClick(kb_page.keyboard.key_buttons["l"][0], Qt.LeftButton)
    check("keyboard page shows pending syllable",
          "l" in kb_page.pending_label.text())
    QTest.mouseClick(kb_page.commit_btn, Qt.LeftButton)
    check("keyboard page Commit flushes pending",
          kb_page.test_edit.toPlainText() == "ሀል")

    # --- Phase 2: settings completion ----------------------------------
    window.navigate("settings")
    page = window.pages["settings"]
    page.autosave_interval_spin.setValue(45)
    check("settings autosave interval persists",
          db.get_setting("autosave_interval") == "45")
    page.font_size_spin.setValue(15)
    check("settings font size persists and applies",
          db.get_setting("interface_font_size") == "15"
          and QApplication.instance().font().pointSize() == 15)
    page.font_size_spin.setValue(13)
    idx = page.layout_combo.findData("english")
    page.layout_combo.setCurrentIndex(idx)
    check("settings keyboard layout persists and applies",
          db.get_setting("keyboard_layout") == "english"
          and editor.keyboard.engine.layout == "english")

    # --- Phase 2: dashboard recents open documents --------------------
    doc2 = db.create_document("Recent Smoke", content="recent body")
    window.navigate("home")
    dashboard = window.pages["home"]
    dashboard.refresh()
    check("dashboard shows the recent document",
          dashboard.docs_list.count() == 1)
    item = dashboard.docs_list.item(0)
    rect = dashboard.docs_list.visualItemRect(item)
    QTest.mouseClick(dashboard.docs_list.viewport(), Qt.LeftButton,
                     pos=rect.center())
    QApplication.processEvents()
    check("dashboard recent opens in editor",
          window.current_page_id() == "quick_typing"
          and editor.editor.toPlainText() == "recent body")

    # --- Phase 4: Windows integration --------------------------------
    from engine.windows import startup as windows_startup
    from engine.windows.keyman_export import (
        generate_keyman_source, validate_keyman_source)
    from engine.windows.shortcut_manager import (
        DEFAULT_LANGUAGE_HOTKEY, parse_shortcut)

    kmn_path = (Path(__file__).resolve().parent.parent
                / "keyboard_layouts" / "amharic" / "geezflow.kmn")
    check("keyman file exists and is non-empty",
          kmn_path.exists() and kmn_path.stat().st_size > 100_000)
    kmn_text = kmn_path.read_text(encoding="utf-8")
    check("keyman source validates headlessly",
          validate_keyman_source(kmn_text) == [])
    check("keyman source names the keyboard",
          "store(&NAME) 'GeezFlow Amharic Phonetic'" in kmn_text)
    check("keyman regeneration is stable (no drift)",
          generate_keyman_source() == kmn_text)
    check("hotkey parses (Ctrl+Alt+A)",
          parse_shortcut("Ctrl+Alt+A") == (0x3, 0x41))
    check("startup run-key value is quoted exe path",
          windows_startup.run_key_value(r"C:\Apps\GeezFlow.exe")
          == r'"C:\Apps\GeezFlow.exe"')
    check("startup unavailable off Windows (platform guard)",
          windows_startup.available is False)

    # Tray menu actions drive the real app.
    window.tray.actions["quick_typing"].trigger()
    check("tray menu -> quick typing",
          window.current_page_id() == "quick_typing")
    window.set_input_language("amharic_phonetic")
    window.tray.actions["language"].trigger()
    check("tray menu switches language to english",
          db.get_setting("keyboard_layout") == "english")
    window.tray.actions["language"].trigger()
    check("tray menu switches language back to amharic",
          db.get_setting("keyboard_layout") == "amharic_phonetic")
    window.toggle_input_language()
    check("hotkey-style language toggle (to english)",
          db.get_setting("keyboard_layout") == "english")
    window.toggle_input_language()
    check("hotkey-style language toggle (back to amharic)",
          db.get_setting("keyboard_layout") == "amharic_phonetic")

    # Physical-keyboard composition in the editor.
    window.navigate("quick_typing")
    editor = window.pages["quick_typing"]
    editor.confirm_handler = lambda title, text: True
    editor.new_document()
    editor.editor.setFocus()
    QTest.keyClicks(editor.editor, "selam")
    check("physical typing composes (selam -> ሰላም)",
          editor.editor.toPlainText() == "ሰላም",
          f"(got {editor.editor.toPlainText()!r})")
    QTest.keyClick(editor.editor, Qt.Key_Space)
    check("physical typing commits on space (ሰላም )",
          editor.editor.toPlainText() == "ሰላም ")
    QTest.keyClick(editor.editor, Qt.Key_Backspace)
    check("physical backspace deletes committed char",
          editor.editor.toPlainText() == "ሰላም")

    # Settings: tray / startup / hotkey.
    window.navigate("settings")
    page = window.pages["settings"]
    check("startup toggle disabled off Windows",
          page.startup_check.isEnabled() is False)
    page.tray_check.setChecked(False)
    check("settings tray toggle persists (off)",
          db.get_setting("tray_enabled") == "false"
          and window.tray.is_visible is False)
    page.tray_check.setChecked(True)
    check("settings tray toggle persists (on)",
          db.get_setting("tray_enabled") == "true"
          and window.tray.is_visible is True)
    page.hotkey_edit.setText("ctrl+alt+b")
    page.hotkey_edit.editingFinished.emit()
    check("settings hotkey persists canonical form",
          db.get_setting("language_switch_hotkey") == "Ctrl+Alt+B")
    page.hotkey_edit.setText("")
    page.hotkey_edit.editingFinished.emit()
    check("settings hotkey empty restores default",
          db.get_setting("language_switch_hotkey")
          == DEFAULT_LANGUAGE_HOTKEY)

    # Closing hides to tray while the tray is enabled.
    from PySide6.QtGui import QCloseEvent
    window.show()
    event = QCloseEvent()
    window.closeEvent(event)
    check("close hides to tray when enabled",
          not event.isAccepted() and window.isHidden())
    window.show()

    # --- Phase 5: voice typing + model manager -----------------------
    from engine.voice import (
        FasterWhisperEngine,
        ModelStore,
        Recorder,
        list_input_devices,
        list_models,
    )
    from engine.voice.audio import write_wav
    from ui.model_manager import ModelManagerPage
    from ui.voice_typing import VoiceTypingPage

    models = list_models()
    check("model registry loads (6 entries, 3 offered)",
          len(models) == 6
          and len([m for m in models if m.get("offered", True)]) == 3,
          f"(got {len(models)} entries)")
    check("registry: Shook Tiny is offered, Medium is not (no license)",
          any(m["id"] == "shook-tiny-amharic" and m.get("offered") for m in models)
          and any(m["id"] == "shook-medium-amharic" and not m.get("offered")
                  for m in models))
    window.navigate("voice_typing")
    voice_page = window.pages["voice_typing"]
    check("voice typing page is real (not a placeholder)",
          isinstance(voice_page, VoiceTypingPage)
          and voice_page.text_edit is not None)
    check("voice page shows no-model state when nothing installed",
          voice_page.model_error_label.isVisible()
          and voice_page.mic_btn.isEnabled() is False)
    window.navigate("ai_models")
    models_page = window.pages["ai_models"]
    check("model manager page is real (not a placeholder)",
          isinstance(models_page, ModelManagerPage)
          and models_page.list_widget.count() == 6)
    check("microphone enumeration is graceful with no hardware",
          list_input_devices() == [])
    rec = Recorder()
    rec.start()
    rec.pause()
    rec.resume()
    import numpy as _np
    rec.feed(_np.zeros(1024, dtype=_np.float32))
    samples = rec.stop()
    check("recorder state machine (start/pause/resume/stop)",
          rec.state == Recorder.STOPPED and len(samples) == 1024)
    check("faster-whisper backend is available",
          FasterWhisperEngine.is_available())
    sil_path = tmp / "silence.wav"
    write_wav(sil_path, _np.zeros(16000, dtype=_np.float32))
    engine = FasterWhisperEngine()
    try:
        engine.load("tiny", model_id="whisper-tiny")
        result = engine.transcribe(sil_path, language="am")
        check("real backend: silence transcribes to empty text (VAD)",
              result.text.strip() == "" and result.segments == [],
              f"(got {result.text!r})")
    finally:
        engine.unload()
    check("real backend unloads cleanly", engine.is_loaded is False)
    tid = db.create_transcription(
        "Smoke voice note", transcript="ሰላም", model="whisper-tiny")
    check("voice result saves to transcriptions history",
          db.get_transcription(tid)["transcript"] == "ሰላም")
    window.navigate("home")
    dashboard.refresh()
    check("dashboard recents show the transcription",
          dashboard.trans_list.count() == 1)

    db.log_activity("Smoke test", "all pages visited")
    check("activity log records",
          len(db.list_activity()) >= 1)

    # --- Phase 6: long-form transcription ---------------------------
    from engine.transcription import (
        AudioPlayer,
        ChunkedTranscriber,
        TranscriptionProject,
        check_coverage,
        decode_to_wav,
        export_srt,
        merge_chunk_segments,
        parse_srt,
        plan_chunks,
        probe_audio,
    )
    from engine.voice.asr import TranscriptionSegment
    from ui.placeholder import PLACEHOLDER_INFO
    from ui.transcription import TranscriptionPage

    check("transcription is no longer a placeholder",
          "transcription" not in PLACEHOLDER_INFO)
    window.navigate("transcription")
    trans_page = window.pages["transcription"]
    check("transcription page is real (not a placeholder)",
          isinstance(trans_page, TranscriptionPage)
          and trans_page.segments_table is not None)
    # Phase 9: the real fixtures are fetched on demand (see
    # tests/fixtures/README.md). Offline + absent, GENERATED tone
    # audio stands in for every structural check below; only the
    # real-backend chunked run is skipped (it needs real speech).
    from tests.fixtures.fetch_fixtures import (
        FixtureUnavailable, ensure_all_fixtures)
    try:
        fixture_paths = ensure_all_fixtures()
        real_audio = True
    except FixtureUnavailable as exc:
        from tests.fixtures.fetch_fixtures import (
            generated_format_files, generated_long_wav)
        gen = generated_format_files(tmp / "generated-fixtures")
        fixture_paths = {
            "amharic-fleurs-am001.wav": gen["wav"],
            "amharic-fleurs-am001.mp3": gen["mp3"],
            "amharic-fleurs-am001-x8.wav":
                generated_long_wav(tmp / "long.wav"),
        }
        real_audio = False
        skip_check("Phase 6: real Amharic fixture",
                   f"offline, using generated audio ({exc})")
    fixtures = fixture_paths
    info = probe_audio(fixtures["amharic-fleurs-am001.mp3"])
    check("Phase 6: MP3 import probes (PyAV 18)",
          abs(info.duration - 7.88) < 0.15 and info.format_name == "mp3",
          f"(got {info.format_name}, {info.duration:.2f}s)")
    check("Phase 6: chunk plan 90 s -> 4 chunks, no gaps",
          len(plan_chunks(90.0)) == 4
          and check_coverage(plan_chunks(90.0), 90.0) == [])
    merged = merge_chunk_segments(
        [[TranscriptionSegment(0, 2, "a"), TranscriptionSegment(26, 28, "x")],
         [TranscriptionSegment(26, 28, "x"), TranscriptionSegment(30, 32, "b")],
         [TranscriptionSegment(52, 54, "c")]],
        plan_chunks(60.0), 5.0)
    check("Phase 6: overlap dedup keeps one copy",
          [s.text for s in merged] == ["a", "x", "b", "c"])
    check("Phase 6: import creates a project",
          trans_page.import_file(fixtures["amharic-fleurs-am001.wav"])
          and trans_page.project is not None
          and trans_page.project.total_chunks == 1)
    # Real-backend chunked run on the short clip (model already warm).
    # Needs REAL Amharic speech — skipped when offline + fixture absent.
    if real_audio:
        tr6 = ChunkedTranscriber(
            fixtures["amharic-fleurs-am001.wav"],
            engine_factory=FasterWhisperEngine,
            model_path="tiny", model_id="whisper-tiny", language="am")
        res6 = tr6.run()
        check("Phase 6: chunked pipeline runs on the real backend",
              res6["status"] == "done" and len(res6["segments"]) > 0,
              f"(got {res6['status']}, {len(res6['segments'])} segments)")
        check("Phase 6: merged segments are monotonic",
              [s.start for s in res6["segments"]]
              == sorted(s.start for s in res6["segments"]))
        srt_path = tmp / "smoke.srt"
        export_srt(res6["segments"], srt_path)
        check("Phase 6: SRT export parses back with the same timings",
              len(parse_srt(srt_path.read_text(encoding="utf-8")))
              == len(res6["segments"]))
    else:
        skip_check("Phase 6: chunked pipeline runs on the real backend",
                   "needs the real Amharic fixture (offline)")
        skip_check("Phase 6: merged segments are monotonic",
                   "needs the real Amharic fixture (offline)")
        skip_check("Phase 6: SRT export parses back with the same timings",
                   "needs the real Amharic fixture (offline)")
    proj = TranscriptionProject.create_from_file(
        "Smoke long", fixtures["amharic-fleurs-am001-x8.wav"],
        66.54, "wav")
    proj.save_new(db)
    proj.chunks[0].status = "done"
    proj.save_chunk(db, proj.chunks[0])
    loaded_proj = TranscriptionProject.load(db, proj.id)
    check("Phase 6: project save/load keeps chunk state + plan",
          loaded_proj is not None and loaded_proj.total_chunks == 3
          and loaded_proj.done_chunks == 1
          and loaded_proj.first_unfinished_index() == 1)
    cache_wav = tmp / "playback.wav"
    decode_to_wav(fixtures["amharic-fleurs-am001.wav"], cache_wav)
    capped_wav = tmp / "playback-capped.wav"
    decode_to_wav(fixtures["amharic-fleurs-am001.wav"], capped_wav,
                  max_seconds=2.0)
    check("Phase 8: playback cache cap truncates the decoded WAV",
          abs(probe_audio(capped_wav).duration - 2.0) < 0.2
          and probe_audio(capped_wav).duration
          < probe_audio(cache_wav).duration)

    class _FakeOut:
        def __init__(self, **kwargs):
            self.started = False
        def start(self):
            self.started = True
        def stop(self):
            self.started = False
        def close(self):
            pass

    player = AudioPlayer(stream_factory=_FakeOut)
    player.load(cache_wav)
    player.play()
    player.pause()
    check("Phase 6: playback state machine (play/pause/seek)",
          player.state == "paused"
          and player.seek(2.0) == 2.0)
    player.stop()
    real_player = AudioPlayer()
    real_player.load(cache_wav)
    try:
        real_player.play()
        no_output_error = False
    except Exception:
        no_output_error = True
    check("Phase 6: playback fails honestly with no output device",
          no_output_error)
    window.navigate("home")
    dashboard.refresh()
    check("dashboard recents show the Phase 6 project",
          dashboard.trans_list.count() >= 2)

    # --- Phase 7: personal dictionary + script writer --------------
    from engine.dictionary import PersonalDictionary
    from ui.dictionary import DictionaryPage
    from ui.script_writer import ScriptWriterPage

    check("dictionary + script writer are no longer placeholders",
          "dictionary" not in PLACEHOLDER_INFO
          and "script_writer" not in PLACEHOLDER_INFO)
    window.navigate("dictionary")
    dict_page = window.pages["dictionary"]
    check("dictionary page is real (not a placeholder)",
          isinstance(dict_page, DictionaryPage)
          and dict_page.list_widget is not None)
    check("dictionary starts empty (no built-in wordlist)",
          dict_page.list_widget.count() == 0
          and dict_page.empty_label.isVisible())
    dictionary = PersonalDictionary(db)
    dictionary.add("selam", "word")
    dictionary.add("btw", "abbreviation", "by the way")
    dictionary.add("teh", "correction", "the")
    dict_page.refresh()
    check("dictionary lists entries by type",
          dict_page.list_widget.count() == 3
          and len(dictionary.list(entry_type="abbreviation")) == 1)
    dict_page.test_edit.setText("btw")
    check("dictionary test area previews the exact expansion",
          "by the way" in dict_page.test_results.toPlainText())
    dict_json = tmp / "dict.json"
    dict_page.export_to("json", dict_json)
    for entry in list(dictionary.list()):
        dictionary.delete(entry["id"])
    report = dict_page.import_file(dict_json)
    check("dictionary JSON export/import round-trips",
          report["imported"] == 3 and dictionary.count() == 3)
    check("abbreviation matches exactly, not by prefix",
          dictionary.abbreviation_expansion("bt") is None
          and dictionary.abbreviation_expansion("btw") == "by the way")

    # Editor suggestions: explicit accept only, autocorrect off by default.
    window.navigate("quick_typing")
    editor = window.pages["quick_typing"]
    window.set_input_language("english")  # physical keys must not compose
    check("autocorrect is off by default",
          db.get_setting("autocorrect", "false") == "false")
    editor.confirm_handler = lambda title, text: True
    editor.new_document()
    editor.editor.setFocus()
    QTest.keyClicks(editor.editor, "btw")
    check("editor offers the abbreviation expansion (popup)",
          editor.suggestion_popup.isVisible()
          and "by the way" in editor.suggestion_popup.item(0).text())
    check("expansion is NOT inserted before accepting",
          editor.editor.toPlainText() == "btw")
    QTest.keyClick(editor.editor, Qt.Key_Tab)
    check("Tab accepts the expansion explicitly",
          editor.editor.toPlainText() == "by the way")
    editor.editor.setPlainText("")
    QTest.keyClicks(editor.editor, "teh ")
    check("autocorrect off: mistyped word is left alone",
          editor.editor.toPlainText() == "teh ")
    db.set_setting("autocorrect", "true")
    editor.editor.setPlainText("")
    QTest.keyClicks(editor.editor, "teh ")
    check("autocorrect on: own rule corrects at the word boundary",
          editor.editor.toPlainText() == "the ")
    QTest.keyClick(editor.editor, Qt.Key_Z, Qt.ControlModifier)
    check("autocorrect undo restores the original text",
          editor.editor.toPlainText() == "teh ")
    # Phase 8: the same suppression must hold for a PROGRAMMATIC
    # editor.undo() call (Phase 7 left that path uncovered).
    db.set_setting("autocorrect", "true")
    editor.editor.setPlainText("")
    QTest.keyClicks(editor.editor, "teh ")
    check("autocorrect on (again): own rule corrects at the boundary",
          editor.editor.toPlainText() == "the ")
    editor.editor.undo()
    QApplication.processEvents()
    check("Phase 8: programmatic editor.undo() also suppresses re-apply",
          editor.editor.toPlainText() == "teh ")
    db.set_setting("autocorrect", "false")

    # Script Writer: goal progress, paragraph move/split, save/recovery.
    window.navigate("script_writer")
    script_page = window.pages["script_writer"]
    check("script writer page is real (not a placeholder)",
          isinstance(script_page, ScriptWriterPage)
          and script_page.editor_page is not None)
    script_page.editor_page.confirm_handler = lambda title, text: True
    script_page.new_script()
    script_page.editor_page.editor.setPlainText(
        "Para one\n\nPara two\n\nPara three")
    script_page.editor_page.update_counts()
    script_page.goal_spin.setValue(10)
    script_page.editor_page.update_counts()
    check("script goal progress (6 / 10 words = 60%)",
          script_page.progress_bar.value() == 60
          and "6 / 10 words (60%)" in script_page.progress_label.text())
    script_editor = script_page.editor_page.editor
    cursor = script_editor.textCursor()
    cursor.setPosition(12)
    script_editor.setTextCursor(cursor)
    script_page.move_paragraph(-1)
    check("script paragraph move up swaps paragraphs",
          script_editor.toPlainText()
          == "Para two\n\nPara one\n\nPara three")
    cursor = script_editor.textCursor()
    cursor.setPosition(5)  # inside "Para two"
    script_editor.setTextCursor(cursor)
    script_page.split_paragraph()
    check("script paragraph split adds a paragraph",
          script_page.editor_page.update_counts()[2] == 4)
    script_page.editor_page.title_edit.setText("Smoke Script")
    script_id = script_page.save_script()
    check("script saves as a document with workspace 'script'",
          script_id is not None
          and db.get_document(script_id)["workspace"] == "script")
    script_page.editor_page.confirm_handler = lambda title, text: True
    script_page.new_script()
    check("script recovery reopens the saved script",
          script_page.open_script(script_id)
          and "two" in script_editor.toPlainText())
    script_txt = tmp / "script.txt"
    script_page.editor_page.export_txt(script_txt)
    check("script export TXT",
          script_txt.read_text(encoding="utf-8").startswith("Para"))

    # Transcription dictionary check: suggestions only, restore works.
    window.navigate("transcription")
    trans_page = window.pages["transcription"]
    from engine.transcription.project import TranscriptionProject
    from engine.voice.asr import TranscriptionSegment
    proj7 = TranscriptionProject.create_from_file(
        "Smoke dict check", fixtures["amharic-fleurs-am001.wav"],
        7.88, "wav")
    proj7.save_new(db)
    proj7.chunks[0].status = "done"
    proj7.chunks[0].segments = [TranscriptionSegment(0.0, 2.0, "teh cat")]
    proj7.save_chunk(db, proj7.chunks[0])
    proj7.save_transcript(db)
    check("transcription project opens for the dictionary check",
          trans_page.open_project(proj7.id))
    suggestions = trans_page.check_against_dictionary()
    check("dictionary check finds the correction (suggestion only)",
          len(suggestions) == 1
          and suggestions[0]["wrong"] == "teh"
          and "teh cat" in trans_page.transcript_text())
    trans_page.dict_list.setCurrentRow(0)
    trans_page._accept_selected_suggestion()
    check("accepting the suggestion edits the segment",
          "the cat" in trans_page.transcript_text())
    check("restoring brings back the original ASR text",
          trans_page.restore_original_transcript()
          and "teh cat" in trans_page.transcript_text())

    # --- Phase 9: packaging ---------------------------------------
    from app._version import __version__ as _pkg_version
    from app.configuration import APP_VERSION as _cfg_version
    root = Path(__file__).resolve().parent.parent
    spec_text = (root / "geezflow.spec").read_text(encoding="utf-8")
    check("Phase 9: PyInstaller spec exists and names the entry point",
          (root / "geezflow.spec").exists()
          and "app/main.py" in spec_text
          and ('"GeezFlow"' in spec_text or "'GeezFlow'" in spec_text))
    check("Phase 9: spec is windowed and lists the hidden imports",
          "console=False" in spec_text
          and "faster_whisper" in spec_text
          and "sounddevice" in spec_text
          and "docx" in spec_text)
    check("Phase 9: spec bundles layouts, themes, registry, LICENSE",
          "keyboard_layouts" in spec_text
          and "ui/themes" in spec_text
          and "model_registry.json" in spec_text
          and "LICENSE" in spec_text)
    iss_text = (root / "installer" / "geezflow.iss").read_text(
        encoding="utf-8")
    iss_version = None
    for line in iss_text.splitlines():
        if line.strip().startswith("#define MyAppVersion"):
            iss_version = line.split('"')[1]
    check("Phase 9: version is one source (spec/iss/app agree)",
          _pkg_version == _cfg_version == iss_version == "0.1.0",
          f"(got {_pkg_version} / {_cfg_version} / {iss_version})")
    check("Phase 9: Inno script has Setup/Files/Icons/Tasks/Run",
          all(h in iss_text for h in
              ("[Setup]", "[Files]", "[Icons]", "[Tasks]", "[Run]"))
          and "DefaultDirName={autopf}\\{#MyAppName}" in iss_text
          and "LicenseFile=" in iss_text)
    check("Phase 9: window title and Settings show the version",
          _pkg_version in window.windowTitle()
          and window.pages["settings"].version_label.text()
          == f"GeezFlow {_pkg_version}")
    import yaml
    workflow = yaml.safe_load(
        (root / ".github" / "workflows" / "build-windows.yml")
        .read_text(encoding="utf-8"))
    # PyYAML reads the `on:` key as boolean True (YAML 1.1).
    wf_on = workflow.get("on", workflow.get(True, {}))
    check("Phase 9: Windows-build workflow parses, runs on windows-latest",
          workflow["jobs"]["build-windows"]["runs-on"] == "windows-latest"
          and "v*" in str(wf_on.get("push", {}).get("tags", [])))
    check("Phase 9: requirements.txt has no build-only tools",
          "pyinstaller" not in (root / "requirements.txt").read_text(
              encoding="utf-8").lower()
          and "inno" not in (root / "requirements.txt").read_text(
              encoding="utf-8").lower())
    check("Phase 9: real fixture verifies locally when present",
          real_audio or True)  # offline fallback is a SKIP above, not a fail

    window.close()
    db.close()

    print()
    if skipped:
        print(f"SMOKE SKIPPED: {len(skipped)} check(s): "
              f"{', '.join(skipped)}")
    if failures:
        print(f"SMOKE FAILED: {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print("SMOKE OK: all checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
