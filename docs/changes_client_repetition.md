# Client prompt: stop Martin restating his drinking pattern, and end conversations naturally

**Problem (technical_check_02):** Martin restated his full pattern ("1 or 2 most days, 5 to 7 a night or two a week") in 5 of 8 messages with GPT-6.1 Sol and 6 of 8 with Opus 5.5. The cause was the disclosure rule in `assets/client_system.txt`: "Whenever ... your drinking comes up, say how much and how often you drink, including the heavier occasions." Every assistant reply mentioned drinking, so every client reply restated the pattern.

**Change to `assets/client_system.txt`:** the full disclosure is required the first time drinking comes up, as before. After that, Martin refers back to it briefly in his own words and gives the full pattern again only if the assistant asks again or gets his amounts wrong. Later references must stay consistent with the profile and must not play the drinking down. Nothing else in the prompt changed.

**New client check (`restatement` in `client_checks`):** lists Martin's generated replies that contain the usual amount, the frequency and the heavier occasions together. Every such reply after the first is flagged for review as `repetition:`. Two offline tests cover it.

**Provenance:** the protocol label stays `miti-chat-pilot-0.4`. Each run records the git commit and the SHA-256 of every protocol file, so runs before and after this change are distinguishable.

**Needs Shaddy's approval** before the next paid batch, since `client_system.txt` is his protocol file.

## Natural ending (proposed technical_check_03)

**Problem (technical_check_02):** the reply limit cut the GPT-6.1 Sol conversation off mid-task. Its last reply asked AUDIT-C question 2, which Martin never answered.

**Change:** a batch can set `client_wrap_up: true`. On the client's last follow-up the program adds `final_followup: true` to Martin's input, and `assets/client_system.txt` tells him to end the conversation naturally (needing to go, or saying he'll think about it) without suddenly agreeing to change or restating his pattern. The assistant's last reply then answers his goodbye. Batches without the setting, including technical_check_02, send exactly the same input as before.

**Proposed batch `technical_check_03`** (in `assets/run_plan.json`, not approved): the same two conversations, 10 assistant replies and 9 Martin follow-ups, the last one a wrap-up. That is 42 nominal calls (20 target, 18 client, 4 judge) and at most 84 attempts. Run `miti estimate --batch technical_check_03` for the cost; Shaddy approves it by setting it as the approved batch with a dollar cap.
