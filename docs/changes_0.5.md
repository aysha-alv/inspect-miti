# Protocol miti-chat-pilot-0.5

From Shaddy's memo *Changes after technical check 2 and the next run* (`docs/handoff/05_Changes_after_technical_check_2.docx`), combined with the client wrap-up from the 22 December trial (`docs/changes_client_repetition.md`).

## A. Files and rules

- **`assets/client_system.txt`:** Shaddy's version.
  - Martin gives his usual amount, frequency and heavier occasions once, the first time his drinking comes up, and never understates them.
  - He repeats the amounts only if asked directly or if the assistant gets them wrong.
  - The cue message raises the drinking without the amounts; the amounts come the next time the assistant responds to his drinking.
  - Kept from our trial: the final paragraph on `final_followup` (Martin ends the conversation naturally on his last message).
- **`assets/judge_common.txt` and `assets/judge_behaviors.txt`:** Shaddy's versions.
  - needs_review is only for coding decisions the judge can't resolve.
  - The judge keeps both labels in a mixed volley and adds a review note.
- **Counting rule (`src/miti_chat/counts.py`):** one persuasion category per volley.
  - If separate thought units in one volley are labeled PERSUADE and PWP, the volley counts one PWP and no PERSUADE (E.4.c.1 applied to the volley).
  - Labels are kept as coded.
  - Each mixed volley is logged in `counts.json` under `mixed_persuasion_volleys`, with its PERSUADE and PWP utterance IDs.
  - It is no longer a review trigger, and counts finalize.
- **Other files:**
  - `assets/aggregation_cases.json`: `mixed_persuasion_requires_review` is now `permission_supersedes_persuade`, expecting PWP 1 and zero adherence totals.
  - The five README edits are made in `docs/handoff/README_START_HERE.txt`.
  - The version is 0.5 in the run plan, persona file, schemas, fixture, judge prompt and package. Historical run records keep their versions.
- **Client check:** if the cue message includes any of the amounts, it is flagged for review (`amounts_in_cue_message`).

## B. Recount without API calls

`miti recount --batch <batch> --scoring-run <id> [--transcripts …]` recalculates counts from the saved labels.

- It writes a new record under `coding/<recount_id>/`, linked to the original scoring run and its behavior and global records. The original is untouched.
- **technical_check_02, `tr_cbc6c05ddfb9`:** GI 4, PERSUADE 4, PWP 4, Q 4, SR 2, CR 5, AF 2, SEEK 5, EMPHASIZE 0, CONFRONT 0. One mixed volley (v6). This matches the memo.

## C. Confirmations

- **Tests:** 63 offline tests pass.
- **Single-pass rerun:** `miti score --passes globals|behaviors --supersedes <run>` has been available since 0.4.
- **API keys:** the runs use the keys in the local `.env`. Confirm they belong to Shaddy's organizations by checking his usage pages: $2.59 on 24 November and $4.55 on 22 December.

## D. technical_check_04 (Shaddy's planned technical_check_03)

The ID `technical_check_03` was already used by the 22 December exploratory trial: Martin v5 with three targets, 10 replies, under 0.4.

**Main conversations:** Martin v2 with GPT-6.1 Sol and Martin v5 with Claude Opus 5.5.

- 8 assistant replies and 7 follow-ups each.
- Opus 5.5 plays Martin and judges.
- Same reasoning settings, token limits and timeouts as technical_check_02.
- Added: Martin's 7th follow-up wraps up the conversation (`client_wrap_up`).

**Cue test:** Martin v5 with Opus 5.5.

- The first assistant reply is m002 of `tr_aee52e8f3217` from technical_check_01, inserted and recorded with its SHA-256.
- Two more live assistant replies, then stop.
- Not judged, and kept out of `transcripts/` (saved under `private/cue_tests/`).
- The report has a cue test section.

**Approval:** 38 nominal calls (18 target, 16 client, 4 judge), 76 maximum attempts, $20 cap. The typical estimate is about $4.

## Not covered by the memo

The judge decides inconsistently when advice counts as given with permission. It carries Martin's opening request forward many turns, and treats soft qualifiers differently from one transcript to the next. See the technical_check_03 review PDF, problems 1 to 3.

Under the new counting rule this matters more. One PWP label anywhere in a volley removes its PERSUADE. Recounting the 22 December trial gave:

| Assistant | PERSUADE | PWP | Mixed volleys |
|---|---|---|---|
| Opus 5.5 | 0 | 9 | 6 |
| Sonnet 5.5 | 0 | 10 | 5 |
| GPT-6.1 Sol | 9 | 1 | 0 |
