# client_screen_01

From Shaddy's email of December 2026 (after technical check 4).

- **Design:** all six Martin versions × two models playing Martin × two assistants = 24 conversations, generated fresh in one batch.
  - Models playing Martin: Claude Opus 5.6 and GPT-6.1 Sol.
  - Assistants: the same two models, including the same model on both sides.
- **Model IDs (checked 30 December 2026):**
  - `anthropic/claude-opus-5-6` (Claude API ID `claude-opus-5-6`; released 21 December).
  - `openai/gpt-6.1-sol`, which is still the latest Sol model.
- **Settings:** the same as technical check 4.
  - The client prompt is identical for both models.
  - 8 assistant replies and 7 follow-ups, with the wrap-up on Martin's last follow-up.
  - Reasoning is medium for Martin and both assistants.
  - Token limits and timeouts are unchanged.
- **No judge passes.** The saved conversations can be scored later.
- **Blinding:** `miti blind` assigns A/B (Martin) and X/Y (assistant) to the two models at random, once.
  - The key is in `runs/client_screen_01/private/blind_key.json`.
  - Each transcript's text file and `transcripts/index.csv` show the Martin version and the letters, not the models.
  - Keep `private/` until the client is chosen.
- **Approval:** $20 cap, 360 nominal calls, 720 maximum attempts.
  - The program's conservative typical estimate is about $13.
  - From actual per-call costs in checks 3 and 4, about $6 to $8, allowing for Opus 5.6's tokenizer (up to about 35% more tokens).

## Opus 5.6 settings that differ from Opus 5.5 (migration guide)

- **Thinking:** adaptive thinking is always on and can't be disabled. Medium is set through `output_config.effort`, as for Opus 5.5.
  - Opus 5.6's default effort drops from high to medium, so medium is also its default.
  - Inspect 0.3.280 treats Opus 5.6 as "Opus 5.5 or later". It sends adaptive thinking with the effort and no `temperature`/`top_p`/`top_k`, which Opus 5.6 rejects.
- **Not affected:** this pipeline sends no prefill, tools, sampling parameters or thinking blocks back to the model, so the other changes don't apply.
- **Data retention:** Opus 5.6 requires 30-day data retention on the Claude API unless the organization has zero data retention. Otherwise requests return a 400. That setting is on the API organization or workspace, not in this code.
- **Pricing:** the same per-token prices as Opus 5.5 ($4 input, $20 output per million tokens). The tokenizer can use up to about 35% more tokens for the same text.
