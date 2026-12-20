# Chilan Voice Profiles Directory

This directory stores the portable voice assets shared between:
- **Local Windows (`VoiceStudio Desktop` over `http://127.0.0.1:3900`)**
- **Google Colab Pro (`inprocess` `k2-fsa/OmniVoice` batch production)**

## How to lock custom cloned voices

1. Design or clone a clean **5–10 second** reference audio clip in VoiceStudio Desktop (no background music, no room reverb).
2. Export the `.wav` file into this directory using the profile key from `../voice_profiles.json`, for example:
   - `chilan_narrator_zh.wav` + `chilan_narrator_zh.txt` (exact transcript of the clip)
   - `chilan_narrator_en.wav` + `chilan_narrator_en.txt`
   - `chilan_ja_keita.wav` + `chilan_ja_keita.txt`
   - `chilan_zh_wangpeng.wav` + `chilan_zh_wangpeng.txt`
3. `VoiceProfileRegistry` automatically discovers `<profile_key>.wav` and `<profile_key>.txt` (or you can set `ref_audio` / `ref_text` explicitly in `../voice_profiles.json`).
4. If no reference clip is placed here yet, Chilan falls back cleanly to OmniVoice's built-in voice-design tags (`instruct` + deterministic `seed`).

## Optional MNN single-kana static audio dictionary

For ultra-short Japanese particle/kana teaching (`[ja:は]`, `[ja:わ]`, `[ja:か]`, `[ja:を]`, etc.), you can place human-verified static clips in:

```text
ja_kana_dict/
  は.mp3
  わ.mp3
  か.mp3
  を.mp3
  ...
```

When present, `narration_audio.py` automatically splices these verified clips in VoiceStudio `chunk_concat` mode instead of generating isolated single-character clips on the fly.
