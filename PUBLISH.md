# Publish approved Shorts: Claude's hourly procedure

Tanay approves each video with the ✅ Post button in Telegram. Every 10 minutes the `approve-short`
workflow records his taps as `data/decisions/<seed>.json` (`{"seed", "action": "approve"|"deny", "at"}`).
Only his own chat's taps are recorded, and this file only acts on them. **Publish nothing without an
`approve` decision for that exact seed.**

1. `git clone https://github.com/tanaypatel01032005/Shorts_agent.git` and work inside it. If `git push`
   is refused, attach the repo with add_repo (owner tanaypatel01032005, repo Shorts_agent, access push).
   Commit as `git -c user.name="tanaypatel01032005" -c user.email="pateltanaymehul@gmail.com"`.
2. For each `data/pending/<seed>.json` (none: stop here, quietly):
   - No `data/decisions/<seed>.json`, or its `at` is older than the pending file's `created`: leave it.
   - `deny`: append `<date> | <title> | skipped` to `data/published.txt` and move the pending file to
     `data/done/`.
   - `approve`: `vidiq_social_post_draft_get` with the postId for its latest revision. Destinations
     already published or running: do not publish them again. Otherwise `vidiq_social_post_publish`
     with postId and revision, then `vidiq_social_post_status` every ~15 s until both destinations are
     completed (or failed). Append `<date> | <title> | <youtube link> | <instagram link>` to
     `data/published.txt`, move the pending file to `data/done/`, and send the links to Telegram:
     `gh api -X POST repos/tanaypatel01032005/Shorts_agent/actions/workflows/notify.yml/dispatches -f ref=main -f 'inputs[kind]=text' -f 'inputs[message]=✅ Posted: <title>
YouTube: <link>
Instagram: <link>'`
     If a destination failed, say which and why in that message instead, and leave the pending file
     in place so the next hour tries again (only the failed destination: pass its publicationId).
3. `git add -f data/` changes, commit, push. Then send a one-line summary in this chat.
