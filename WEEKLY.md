# Weekly analytics review: Claude's procedure (Sundays)

Goal: learn from our own numbers which hooks, topics and lengths keep viewers, and feed that into the
daily scripts via data/insights.md. Read-only on YouTube and Instagram: change no video, publish nothing.

1. `git clone https://github.com/tanaypatel01032005/Shorts_agent.git`, work inside it. If `git push` is
   refused, attach the repo with add_repo (owner tanaypatel01032005, repo Shorts_agent, access push).
   Commit as `git -c user.name="tanaypatel01032005" -c user.email="pateltanaymehul@gmail.com"`.
2. From `data/published.txt`, take every video posted in the last 28 days (skip "skipped" lines).
3. For each, with free vidIQ tools only: YouTube `vidiq_video_stats` (views, average view duration,
   average % viewed; viewed vs. swiped away if returned) and `vidiq_video_performance` (vs. the channel's
   other Shorts at the same age); Instagram `vidiq_instagram_my_post_analytics` (plays/reach, average
   watch time, shares/sends, saves, likes). Read each video's script from `seed/<folder>/script.json`.
4. If fewer than 5 videos have 3+ days of data, write nothing new; just send the short table below.
5. Otherwise compare the best and worst by average % viewed and swipe-away (YouTube) and by sends and
   watch time (Instagram). Look for patterns: the kind of opening question, topic area, length, whether
   line 2 surprised, the shareable fact. Separate real patterns from noise: say how many videos each
   rests on; with under 3 examples call it a hunch.
6. Add a dated block at the top of `data/insights.md`: at most 5 concrete, actionable lessons (e.g.
   "Questions about food beat questions about sky (3 vs 3, 71% vs 48% viewed): pick more food topics").
   Never contradict a rule Tanay set (question first, realistic moving visuals, his voice choice); suggest
   such changes to him instead. Push.
7. Send Tanay a Telegram summary with the notify workflow (kind=text): a small table (title, YouTube
   views and % viewed, Instagram plays and sends) and the lessons in plain words, then end with a
   one-line summary here.
