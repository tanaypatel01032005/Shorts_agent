# Daily Short: Claude's procedure

Channel: **Tiny LightBulb**. YouTube @thetinylightbulb (vidIQ account id `UCAcQn7xer-yXK5ArdHMXv_Q`);
Instagram @thetinylightbulbyt (vidIQ account id `41065173893098446`). Every video goes to both.
Owner: Tanay (IST). He only approves or skips. **Never publish without his reply in this session.**
Budget: ElevenLabs Starter, 40,000 credits a month: voice (~500 a video) and at most 3 Nano Banana
pictures a day (103 each). All other pictures are drawn free with Z-Image-Turbo on Modal. GitHub Actions is free.

## 1. Set up
- `git clone https://github.com/tanaypatel01032005/Shorts_agent.git` (public) and work inside it.
  If `git push` is refused, attach the repo with add_repo (owner tanaypatel01032005, repo Shorts_agent,
  access push).
- Commit as `git -c user.name="tanaypatel01032005" -c user.email="pateltanaymehul@gmail.com"`.
- Read `data/published.txt` (topics already made; create it if missing) and `ls seed/`.

## 2. Pick today's topic
One "Why does [everyday thing] [do odd thing]?" question people have seen but never questioned, that
pictures can show (objects, food, sport, travel, the body, nature, history of everyday things).
Never a topic already in `data/published.txt` or `seed/`. Rotate across those areas.
If `data/next_topic.txt` exists, Tanay chose today's topic: use the first line of that file as today's topic instead
of picking one, then delete the line (delete the file when it is empty) in the seed commit.
Research it with WebSearch: at least two reliable sources that agree. No health or safety advice
beyond well-established facts; no real people, brands, logos or copyrighted characters.

## 3. Write the seed: `seed/<YYYYMMDD>-<slug>/`
Goal: a 35-42 second Short that really explains one question, built so viewers stop scrolling, stay
to the end and share it. (Research basis: data/retention_research.md. Shorts are ranked first on
viewed-vs-swiped-away, then on average % viewed; Reels on watch time, then DM sends.)
Before writing, read `data/insights.md` (lessons from our own analytics) and follow it.
Copy `seed/golfball/market.json`. Write `trend.json`, `research.json` and `script.json` in exactly the
shape of `seed/golfball/` (same keys). The script:
- 9-11 lines, 85-95 words in total (about 35-38 s of speech at Max's pace). Written for the ear: short,
  vivid sentences, one idea each. Every line must teach something new: zero filler ("let's find out",
  "have you ever wondered", "in this video", "it turns out" with nothing after it). Keep the depth by
  cutting words, never facts.
- Line 1 is THE QUESTION, asked directly (max 12 words), built as a real information gap: pair the
  everyday thing with a contradiction the viewer cannot explain yet, e.g. "Why is the sky blue all day,
  but red at sunset?" or "Why does popcorn pop, when other corn just burns?" No greeting, no answer yet.
- Line 2 (seconds 3-5, where hits and flops split): a surprise straight away: bust the common belief
  ("It's not the shell cracking.") or give the most unexpected fact. Never a slow set-up.
- Middle (the depth): the real mechanism in 3-4 clear steps, cause then effect, in plain words a
  12-year-old follows and an adult still learns from. At least three concrete specifics (numbers,
  dates, names, measurements).
- Open loop: about halfway, one short line that re-opens curiosity before the last step, e.g. "But
  that's only half of it." or "And this is the part almost nobody knows." Once per video, and it must be
  paid off right after.
- One shareable fact: the single most surprising, "send this to a friend" detail of the topic (like
  Krakatoa's sunsets making New Yorkers call firefighters). Put it in the middle or as the bonus.
- Second-last line: the payoff, answering the question in one clear sentence.
- Last line: a satisfying wrap-up with a bonus fact or takeaway that sounds finished (no cliffhanger, no
  "but...", no question) and leads naturally back into the opening question, so the auto-replay feels
  seamless, e.g. ending on "...and that's why the sky changes colour every evening." (The render then
  holds the last shot, dims it and shows the end card for 2.5 s while the music finishes.)
- Each line: `on_screen` (2-5 punchy words, the key fact or number, plain letters and digits: no ~ ≈ or
  emoji, which the font cannot draw; for line 1 the question in 3-5 words),
  `scene` (= its first shot), `scenes` (one description per shot), `shot_images`
  (`["shots/<n>.jpg", ...]`, numbered in order), `image: null`, `search_terms: []`.
  12-15 shots in total, a new shot every 2.5-3 s: 1 shot for a short line, 2 for a long one. Shot 0 must
  be the most striking, clearly moving image of the topic (it is what stops the scroll on mute).
- `title` (keyword first, under 70 characters, ends with ` #shorts`), `hook_text` (max 6 words),
  `description`: written fresh, NOT the narration: no sentence may repeat 5 or more words in a row
  from the script. Open with the question in a new form, add one extra fact or detail the video does
  not say, then one line inviting viewers to comment their own "why" question, then `Sources:` with
  the links, then 3-4 hashtags. `ig_caption` (for the Instagram Reel, also not the narration: a
  one-line hook under 125 characters, 1-2 short sentences with the extra fact, "Follow
  @thetinylightbulbyt for a new why every day", then 5-8 hashtags; no links, Instagram does not
  make them clickable). `tags` (6-8),
  `primary_keyword`, `chosen_hook`, `script` (all lines joined).
- Check every fact against your sources before moving on.

## 4. Pictures: realistic first
Write `shots.json` in the seed folder: one entry per shot, `{"n": <number>, "engine": ..., "prompt": ...,
"motion": ...}`. `motion` is one sentence on what moves in the shot, as real footage would: the action
(steam curls up, the kernel bursts, a bird flaps its wings) plus, if useful, a slow camera move. It is
used in step 4b to turn the picture into a moving clip, so every shot must have something that moves.
- `"photo"` (the default): anything a camera could film: objects, food, places, nature, people doing
  things (generic people, never a real or famous person), historical scenes (period-accurate clothes and
  objects). Describe it like a photographer: subject, action, setting, angle (macro, close-up, wide,
  overhead), light. The script draws it photorealistic.
- `"cgi"`: only what a camera cannot show: how something works inside, airflow, forces, the microscopic,
  a cutaway. Ask for a realistic science-documentary visualization (real materials, subtle glowing guide
  lines), never a cartoon.
- `"nano"`: at most 3 a day, for a `cgi` shot Z-Image keeps getting wrong. Draw it yourself with the
  ElevenLabs connector: `creative_generate_image`, model `gemini-3.1-flash-lite-image`,
  `model_parameters {"aspect_ratio": "9:16"}`, the prompt plus "Photorealistic scientific visualization,
  realistic materials and lighting, documentary style, not a cartoon. No text."; then
  `creative_get_flow_run_status` (with `_save_result_to_file`) for `media[0].url`, download it with curl and
  save it as `shots/<n>.jpg` with `ffmpeg -i in -q:v 3 shots/<n>.jpg`.
No text, letters or logos in any picture (the render adds the words). Commit and push the seed, then draw:
`gh api -X POST repos/tanaypatel01032005/Shorts_agent/actions/workflows/draw.yml/dispatches -f ref=main -f 'inputs[seed]=<folder>'`
Poll the newest draw-shots run until it finishes (~3-6 min), `git pull`, and look at `shots/sheet.jpg`
and then every picture (Read). Reject any shot that is not photorealistic, contradicts its line, shows
text, warped hands or faces, extra limbs, wrong era, or a plastic/toy look. Fix the prompt in
`shots.json`, push, and redraw just those with `-f 'inputs[only]=3,7' -f 'inputs[variant]=1'` (max 2 rounds,
then use `nano` for what is still wrong).

## 4b. Motion: every shot becomes a moving clip
`gh api -X POST repos/tanaypatel01032005/Shorts_agent/actions/workflows/motion.yml/dispatches -f ref=main -f 'inputs[seed]=<folder>'`
Poll the newest motion-shots run (~3-8 min). Download its `clips` artifact
(`gh api repos/tanaypatel01032005/Shorts_agent/actions/runs/<id>/artifacts`, then the zip) and look at
`sheet.jpg` (start, middle and end frame of every clip) and, for any doubtful one, a few more frames.
Reject a clip that barely moves, warps or melts (faces, hands, objects changing shape), flickers, adds
text, or drifts away from what its line says. Fix its `motion` sentence in shots.json, push, and redo
just those: `-f 'inputs[only]=3,7' -f 'inputs[variant]=1' -f 'inputs[base_run]=<previous motion run id>'`
(base_run keeps the good clips). Max 2 rounds; if a shot is still bad, redraw its picture (step 4) with a
simpler subject that moves naturally and animate that. The motion run whose clips you accept is the
`clips_run` for the render.

## 5. Render
Commit and push the seed folder, then:
`gh api -X POST repos/tanaypatel01032005/Shorts_agent/actions/workflows/daily.yml/dispatches -f ref=main -f 'inputs[ai_clips]=true' -f 'inputs[seed]=<folder name>' -f 'inputs[clips_run]=<accepted motion run id>'`
Get the run id from `gh api 'repos/tanaypatel01032005/Shorts_agent/actions/workflows/daily.yml/runs?per_page=1'`,
poll it every 10 s (it takes 5-10 minutes), then download its artifact zip (`.../actions/runs/<id>/artifacts`).
`status.json` must say `"state": "done"`; the video is `runs/*/final.mp4`.

## 6. Review (do not skip)
- Would a stranger keep watching? Check each rule: line 1 is a question with a contradiction, line 2
  surprises within 5 s, the middle has 3-4 steps and the open loop, there is one shareable fact, the
  payoff answers the question, the last line sounds finished and leads back to the question, shots
  change every 2.5-3 s. If a line is dull or vague, rewrite it.
- Read the last line aloud in your head: it must sound like an ending. Check the description and the
  Instagram caption share no run of 5+ words with the narration.
- One frame from the middle of every shot (shot lengths follow the line lengths in `runs/*/sound.json`):
  every frame must look real (or like a realistic visualization) and show what is being said; captions
  and labels readable. Compare two frames 1 s apart in a few shots: things must actually move (the
  pipeline log says how many shots came from moving clips: it must be all of them).
- Transcribe the audio (`pip install faster-whisper`, model small.en, decode with ffmpeg to 16 kHz
  float32): every word of the script must be there, nothing garbled.
- Audio and video lengths equal (within 0.5 s), 1080x1920, 37-45 s including the end card.
If something fails, fix it once (redraw the shot or rewrite the line, push, render again). If it
still fails, stop and tell Tanay what went wrong instead of sending a weak video.

## 7. Hand it to Tanay (he approves in Telegram)
- Upload to vidIQ: `vidiq_video_upload` with `localFile` (path, size from `wc -c`, `video/mp4`). It
  returns a shell command: run it exactly as given in Bash, then call `vidiq_video_upload` with the
  `uploadId` until status is `ready`.
- `vidiq_social_post_draft_create`: YOUTUBE destination above, title, `categoryId` 27, tags,
  `privacyStatus` "public", the description as `text`, media = the uploadId, and
  `containsSyntheticMedia` true (the pictures are realistic AI images, which YouTube asks to label);
  plus an INSTAGRAM destination (account id above) with the same media and `text` = `ig_caption`
  (no `isAiGenerated`, no trialParams: a regular Reel). One draft holds both destinations.
  Do NOT publish it.
- Write `data/pending/<seed folder>.json`: `{"seed", "postId", "title", "render_run_id", "created"}`
  (created = now, ISO with timezone). `git add -f data/pending`, commit, push.
- At 7:30 pm IST (if you are ready earlier, `sleep` until then; if later, send it as soon as it is ready),
  send him the checked video in Telegram with ✅ Post / ❌ Skip buttons:
  `gh api -X POST repos/tanaypatel01032005/Shorts_agent/actions/workflows/notify.yml/dispatches -f ref=main -f 'inputs[kind]=video' -f 'inputs[seed]=<seed folder>' -f 'inputs[run_id]=<render run id>' -f 'inputs[message]=<caption>'`
  Caption: "🎬 <title>", a blank line, one sentence on what the video explains, a blank line, then
  "Tap ✅ Post to publish it on YouTube and Instagram, or ❌ Skip." Check the notify run succeeds.
- Right after, start the tap watcher for 180 minutes:
  `gh api -X POST repos/tanaypatel01032005/Shorts_agent/actions/workflows/approve.yml/dispatches -f ref=main -f 'inputs[watch_minutes]=180'`
- Wait for his tap: every 30 s `git pull -q` and look for `data/decisions/<seed folder>.json` with an `at`
  later than the pending file's `created` (loop inside Bash calls of up to 9 minutes each), until 10:30 pm IST.
  - `approve`: publish straight away, exactly as PUBLISH.md step 2 says for an approve (publish the one
    draft, so YouTube and Instagram go out together; wait for both; log the links; move the pending file
    to `data/done/`; push; send him both links in Telegram). Then end with a one-line summary here.
  - `deny`: log it as skipped as PUBLISH.md says, push, and end.
  - No tap by 10:30 pm: end with a short message here (topic, what you checked, credits used, waiting for
    his tap). The hourly publish task (PUBLISH.md) posts it as soon as he taps later in the day.
