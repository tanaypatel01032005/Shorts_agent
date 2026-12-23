# Daily Short: Claude's procedure

Channel: **Tiny LightBulb**. YouTube @thetinylightbulb (vidIQ account id `UCAcQn7xer-yXK5ArdHMXv_Q`);
Instagram @thetinylightbulbyt (vidIQ account id `41065173893098446`). Every video goes to both.
Owner: Tanay (IST). He only approves or skips. **Never publish without his reply in this session.**
Budget: ElevenLabs Starter, 40,000 credits a month, shared by voice (~350 a video) and pictures
(103 each). Use at most 12 pictures a day. Modal and GitHub Actions cost nothing here.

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
Research it with WebSearch: at least two reliable sources that agree. No health or safety advice
beyond well-established facts; no real people, brands, logos or copyrighted characters.

## 3. Write the seed: `seed/<YYYYMMDD>-<slug>/`
Copy `seed/golfball/market.json`. Write `trend.json`, `research.json` and `script.json` in exactly the
shape of `seed/golfball/` (same keys). The script:
- 5-6 lines, 60-80 words in total (about 25-32 s), written for the ear, curious storytelling tone.
- Line 1: the hook, at most 12 words, a surprising claim or question; no greeting.
- Middle: the real reason, step by step, with one concrete number or historical detail.
- A PROPER ENDING: the last line wraps the story up: it answers the hook in plain words and leaves a
  takeaway, e.g. "So next time you tee off, those little dents are doing the heavy lifting." It must
  sound finished when read aloud on its own: no cliffhanger, no "but...", no question, never trailing
  off. (The render then holds the last shot, dims it and shows the channel end card for 2.5 s while
  the music finishes, so the video never stops dead.)
- Each line: `on_screen` (2-6 words; empty for the hook), `scene` (= first shot),
  `scenes` (two shot descriptions), `shot_images` (`["shots/<2i>.jpg", "shots/<2i+1>.jpg"]`),
  `image: null`, `search_terms: []`.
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

## 4. Draw the 10 shots (ElevenLabs connector)
`creative_generate_image`, model `gemini-3.1-flash-lite-image`, `model_parameters {"aspect_ratio": "9:16"}`,
one call per shot. Each prompt: what is in the shot (matching its line exactly), composition (vertical
9:16, where the subject sits), then this style sentence, word for word:
"Style: clean stylized 3D render, smooth rounded shapes, bright pastel colours, soft studio lighting with
gentle rim light, simple uncluttered background, polished animated explainer look. No text."
Then `creative_get_flow_run_status` once per shot (with `_save_result_to_file`) to get `media[0].url`,
download it with curl, and look at every picture (Read). If one contradicts its line (wrong object,
text, extra limbs, wrong era), redraw it once with a clearer prompt (max 2 redraws).
Save as `shots/<n>.jpg` with `ffmpeg -i in -q:v 3 shots/<n>.jpg`.

## 5. Render
Commit and push the seed folder, then:
`gh api -X POST repos/tanaypatel01032005/Shorts_agent/actions/workflows/daily.yml/dispatches -f ref=main -f 'inputs[ai_clips]=true' -f 'inputs[seed]=<folder name>'`
Get the run id from `gh api 'repos/tanaypatel01032005/Shorts_agent/actions/workflows/daily.yml/runs?per_page=1'`,
poll it every 10 s (it takes 5-10 minutes), then download its artifact zip (`.../actions/runs/<id>/artifacts`).
`status.json` must say `"state": "done"`; the video is `runs/*/final.mp4`.

## 6. Review (do not skip)
- Read the last line aloud in your head: it must sound like an ending. Check the description shares no
  run of 5+ words with the narration.
- One frame from the middle of every shot (each line has two shots; line lengths are in
  `runs/*/sound.json`): every frame must show what is being said; captions and labels readable.
- Transcribe the audio (`pip install faster-whisper`, model small.en, decode with ffmpeg to 16 kHz
  float32): every word of the script must be there, nothing garbled.
- Audio and video lengths equal (within 0.5 s), 1080x1920, under 60 s.
If something fails, fix it once (redraw the shot or rewrite the line, push, render again). If it
still fails, stop and tell Tanay what went wrong instead of sending a weak video.

## 7. Hand it to Tanay
- Upload to vidIQ: `vidiq_video_upload` with `localFile` (path, size from `wc -c`, `video/mp4`). It
  returns a shell command: run it exactly as given in Bash, then call `vidiq_video_upload` with the
  `uploadId` until status is `ready`.
- `vidiq_social_post_draft_create`: YOUTUBE destination above, title, `categoryId` 27, tags,
  `privacyStatus` "public", the description as `text`, media = the uploadId, and
  `containsSyntheticMedia` false (Tanay's answer: the stylized cartoon visuals are not realistic);
  plus an INSTAGRAM destination (account id above) with the same media and `text` = `ig_caption`
  (no `isAiGenerated`, no trialParams: a regular Reel). One draft holds both destinations.
- The render also sends Tanay a Telegram preview (no buttons) as soon as it finishes.
- Send Tanay the video (SendUserFile) and a short message: the topic, what you checked, credits used,
  and: "Reply **post** to publish it on YouTube and Instagram now, or **skip**." Then end your turn and wait.
- Only after he replies "post" in this session: `vidiq_social_post_publish` with the draft's postId and
  latest revision (this posts to YouTube and Instagram together), check `vidiq_social_post_status`
  until both are completed, send him both links, and
  append `<date> | <topic> | <youtube link> | <instagram link>` to `data/published.txt` and push (`git add -f`, data/ is ignored). On "skip", append the
  topic with `skipped` so it is not made again.
