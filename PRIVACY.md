# GeezFlow privacy

- **Local-first.** Documents, settings, dictionary entries, activity
  history and transcription projects live in a local SQLite file under
  the OS app-data directory. Nothing is uploaded anywhere.
- **No account.** GeezFlow never asks you to sign in.
- **No analytics.** No usage tracking, no telemetry, no crash reporting
  without your explicit consent. (Audited in Phase 8: no telemetry or
  analytics identifiers exist anywhere in GeezFlow's own code, and a
  test scans the source tree for them on every run.)
- **Voice.** Speech recognition runs locally (Phase 5+). No audio is
  sent to any server by default.
- **Models.** Speech models are downloaded only when you ask for them,
  from the model manager. Each model's license is shown before download.
  Model downloads are the app's only network use: the app makes no
  other network calls (no update check, no license check, no crash
  upload). Note: faster-whisper itself contacts Hugging Face
  internally when a model is loaded by name or Hub id — that only
  happens when you install or load a model.
- **Microphone.** The app requests microphone access only when you open
  a voice feature, and only for that session.
- **Logs.** The activity log (History page) records events only —
  document titles, file names, model names, chunk counts, setting
  changes and word counts. It never records document text,
  transcript text or audio. (Audited in Phase 8; a voice-typing entry
  that used to log the first line of recognised text was fixed.)
