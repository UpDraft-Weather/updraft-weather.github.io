# Operating Updraft

Updraft runs itself on GitHub Actions. This guide covers what runs when, how to test, how to pause, and where
to change things. For an overview, see the [README](../README.md).

## Schedules

| Workflow | When | What it does |
|---|---|---|
| **Daily weather graphic** (`daily.yml`) | Starts around 5 AM and waits until 6:00 AM Central | Daily graphic → Facebook, Instagram, phones; rebuilds the website and app. Only one run can post each day: the first to claim the day posts, and the others just rebuild the site. |
| **Storm alerts** (`alerts.yml`) | Always on: a watch that checks every 3 minutes | New NWS warnings and watches → alert graphic, post and push; all-clear when they end. Every other check also runs the *rain near me* nowcast. |
| **Extra posts** (`extras.yml`) | Hourly | Plans the day each morning (`status/plan.json`), then posts each extra at its planned time. |
| **Health check** (`health.yml`) | Every 2 hours, plus Sunday ~7 PM | Checks posting, the website, workflows, the Facebook token and OneSignal. Sunday also writes the weekly report. |
| **Rain alerts test** (`rain-check.yml`) | By hand | Runs the rain nowcast once and prints what it would send. Nothing is sent. |
| **Test notification** (`test-notification.yml`) | By hand | Sends a test push to subscribed phones. |

## Testing without posting

Actions → pick the workflow → **Run workflow**:

- **Daily weather graphic:** untick *Post to Facebook*. The graphic and website still rebuild, and the log says
  `Skipping Facebook and phone notifications.`
- **Extra posts:** pick the post (or *auto*) and untick *Post to Facebook and send notifications*. The graphic lands
  in `preview/`.
- **Storm alerts:** untick the post box for a single check that posts nothing.
- **Rain alerts test:** always a dry run.

Both post boxes are ticked by default, so untick them every time you test.

Preview on your own computer: `pip install -r requirements.txt && python -m playwright install chromium`, then
`python -m weather_post.main --sample --sample-alerts` and `python -m weather_post.alerts --sample`. Graphics land
in `site/` and `build/`. Sample runs use made-up alerts, so never post them.

## Pause switch

Open an issue titled **`pause`** (or `pause: reason`). While it is open, nothing posts to Facebook or Instagram
and no phone notifications go out. Everything else, including the website, keeps running. Close the issue to
resume. Only the owner, members and collaborators can pause. You can also set `"paused": true` in `config.json`.
Posts that come due while paused are skipped, not saved for later.

## When something breaks

The health check opens one issue, **⚠️ Updraft needs attention**, @-mentions the owner and adds a comment for each
new problem. It closes the issue on its own once everything is back to normal. It checks for:

- a missed morning post (after 7:30 AM)
- a stale website
- failed or stalled workflows
- the Facebook token (and how many days until it expires)
- OneSignal
- sponsor spots ending soon

## Secrets

Settings → Secrets and variables → Actions:

| Secret | Used for |
|---|---|
| `FB_PAGE_ID` | The Updraft Facebook page |
| `FB_PAGE_TOKEN` | Posting to Facebook and Instagram, and reading post stats for smart timing |
| `ONESIGNAL_REST_API_KEY` | Sending phone notifications |

Generate the page token with every permission the Updraft Poster app asks for, including
`pages_read_user_content` and `read_insights`. Without those two, posting still works, but smart timing learns from
Instagram likes instead of Facebook views. You can see which source it used in `status/audience.json` under
`metric`.

## Phone notifications

People install the app from `/app/` and turn on alerts in the app, picking towns and topics. Each phone is
tagged in OneSignal with its towns (`town_<name>`), its topics (`daily`, `evening`, `tropical`, `marine`,
`fishing`, `fishgood`, `rain`) and, for rain alerts, its area (`rcell`). The app re-saves its tags every time it
opens, so phones fix themselves.

- The OneSignal App ID goes in `config.json` under `push.onesignal_app_id`.
- Set `push.enabled` to `false` to stop all sending.

## Rain near me

`weather_post/rainnow.py` reads the two newest NWS radar composites over the area. It works out which way the
rain is moving and alerts the areas, about 3 miles across, that it will reach in 15–45 minutes. Limits:

- at most one alert every 3 hours per area
- none while it is already raining there
- none between 10 PM and 6 AM unless the rain is heavy

State is kept in `status/rain_now.json`.

## Extra posts and smart timing

Change the extra posts in `config.json` under `extras`:

- evening forecast
- rain recap (after 0.25"+ at a county gauge)
- weekend marine (Fridays)
- week in review (Sundays)
- tropical updates
- fishing report and weekend fishing outlook
- the daily Reel

Each morning `timing.py` picks a time for each post within its window. It weighs that day's weather (for example,
the evening post goes out earlier when storms are coming) and when posts have done best. About 1 day in 4 it
tries a new time so it keeps learning. Today's plan and the reasons are in `status/plan.json`.

## Sponsors

Add a sponsor in `sponsors.json` (copy the `_example` entry). Pick its placements (`daily`, `fishing`, `extras`,
`reel`, `web`, `app`) and its start and end dates. Sponsors rotate by day and never appear on storm alerts or
tropical posts. The health check warns two weeks before a sponsorship ends. The sales page is
`web/advertise.html`.

## Turning things off

- **Storm alerts:** `"enabled": false` under `alerts` in `config.json`, or disable the *Storm alerts* workflow.
- **One extra post:** turn it off under `extras` in `config.json`.
- **Everything at once:** the pause switch above.

---

Updraft is an independent page. For official warnings, always follow the National Weather Service
(weather.gov/hgx), NOAA Weather Radio and local emergency officials.
