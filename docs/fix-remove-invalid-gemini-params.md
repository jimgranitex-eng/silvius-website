Removed invalid Gemini parameters (frequency_penalty and presence_penalty) from `run_ai_task` and `run_ai_task_v2` in `app.py`.

Reason: Google Gemini rejects OpenAI-style penalty parameters and they caused the AI path to crash and fall back to the RSS scraper. These parameters were removed; `genai_kwargs` now contains only `max_output_tokens` and `temperature`.

Verification steps performed:
- Scanned `app.py` for `frequency_penalty` and `presence_penalty` (no matches).
- Inspected `run_ai_task` and `run_ai_task_v2` to confirm `genai_kwargs` contains only `max_output_tokens` and `temperature`.
- Ran `py -3 -m py_compile app.py` and import smoke-test `import app` locally to ensure no import-time errors.

If you need a separate code commit (non-empty) that alters `app.py` content, I can make a minor comment update and commit that to record a non-empty change.