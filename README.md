# Updraft: daily forecast

Every morning at about 6:00 AM Central, a GitHub Actions workflow pulls the National Weather Service forecast for six Brazoria County towns, draws the Updraft forecast graphic, posts it to the Updraft Facebook page, and updates the website at **https://updraft-weather.github.io**.

| File | What it is |
|---|---|
| `config.json` | Towns, brand name, hashtags, Facebook page link |
| `weather_post/main.py` | Fetch forecast, draw graphic, build site, post to Facebook |
| `weather_post/template.html` | Layout of the daily graphic |
| `weather_post/site_template.html` | Layout of the website |
| `.github/workflows/daily.yml` | The 6 AM schedule |

**Secrets** (Settings → Secrets and variables → Actions): `FB_PAGE_ID` and `FB_PAGE_TOKEN`.

**Run by hand:** Actions → Daily weather graphic → Run workflow. Untick *Post to Facebook* for a website-only run; tick *force* to post again on the same day.

**Preview locally:** `pip install -r requirements.txt && python -m playwright install chromium && python -m weather_post.main --sample`
