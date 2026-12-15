# Updraft: daily forecast and storm alerts

**Daily graphic (about 6:00 AM Central):** pulls the National Weather Service forecast for six Brazoria County towns, adds expected rain amounts, rain measured in the last 24 hours, feels-like temperatures, wind gusts, sunrise and sunset and any active alerts, draws the Updraft graphic, posts it to the Updraft Facebook page, and updates **https://updraft-weather.github.io**.

**Storm alerts (checked every 10 minutes):** when the NWS issues a new warning or watch for one of the towns, it draws an alert graphic (NWS hazard color, towns included, hail and wind details, live radar, what to do) and posts it. Updates and extensions of an alert that was already posted are not reposted. At most 3 alerts per check and 6 per hour are posted.

| File | What it is |
|---|---|
| `config.json` | Towns, rain gauges, which alerts get posted (`alerts.post_events`), which only show as a banner (`alerts.banner_extra_events`), brand, hashtags |
| `weather_post/main.py` | Daily graphic, website and post |
| `weather_post/alerts.py` | Alert checker, alert graphic and post |
| `weather_post/nws.py` | National Weather Service data: forecast, rain amounts, rain gauges, alerts, sunrise/sunset |
| `weather_post/template.html` | Daily graphic layout |
| `weather_post/alert_template.html` | Alert graphic layout |
| `weather_post/site_template.html` | Website layout (its alert banner also checks the NWS live in the visitor's browser) |
| `.github/workflows/daily.yml` | The 6 AM schedule |
| `.github/workflows/alerts.yml` | The 10-minute alert check |
| `status/` | What has been posted, so nothing posts twice |

**Secrets** (Settings → Secrets and variables → Actions): `FB_PAGE_ID` and `FB_PAGE_TOKEN`.

**Phone notifications:** people install the app from `/app/` (Share → Add to Home Screen), open it, and tap
*Turn on notifications*, picking their towns and whether they want the 6 AM forecast. Storm alerts and the daily
forecast are sent through OneSignal's free web push plan. Setup: put the OneSignal App ID in `config.json` under
`push.onesignal_app_id`, and the REST API key in the `ONESIGNAL_REST_API_KEY` secret. Set `push.enabled` to
`false` to stop sending.

**Turn alerts off:** set `"enabled": false` under `alerts` in `config.json`, or disable the *Storm alerts* workflow in the Actions tab.

**Run by hand:** Actions → pick the workflow → Run workflow. Untick *Post to Facebook* to test without posting.

**Preview locally:** `pip install -r requirements.txt && python -m playwright install chromium`, then `python -m weather_post.main --sample --sample-alerts` and `python -m weather_post.alerts --sample` (graphics land in `site/` and `build/`).

Updraft is an independent page. For official warnings, always follow the National Weather Service (weather.gov/hgx), NOAA Weather Radio and local emergency officials.

**Extra posts** (`weather_post/extras.py`, runs hourly from `.github/workflows/extras.yml`):
evening "tomorrow" forecast (7:30 PM), rain recap after a day with 0.25"+ at a Brazoria County gauge (7 PM),
weekend marine forecast for Freeport (Fridays 3 PM), week in review (Sundays 5:30 PM), and tropical updates
when the National Hurricane Center is watching the Gulf (once a day, plus right away for a new storm).
Change times or turn any of them off in `config.json` under `extras`. To test one without posting:
Actions → Extra posts → Run workflow → pick the post and untick "Post"; the graphic lands in `preview/`.
Storm alerts also post an **all clear** when an alert we posted ends (`alerts.all_clear` in `config.json`).
