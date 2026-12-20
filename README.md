<p align="center">
  <img src="docs/images/banner.jpg" alt="Updraft: your forecast every morning at 6" width="100%">
</p>

<p align="center">
  <b>Fully automated weather for Brazoria County, Texas.</b><br>
  Daily forecast graphics, storm and rain alerts, HD local radar and a free phone app,
  run end to end by GitHub Actions.
</p>

<p align="center">
  <a href="https://updraft-weather.github.io"><img alt="Website" src="https://img.shields.io/badge/website-updraft--weather.github.io-3ddcff?style=flat-square"></a>
  <a href="https://updraft-weather.github.io/app/"><img alt="App" src="https://img.shields.io/badge/app-free%20·%20iPhone%20%26%20Android-0b1838?style=flat-square"></a>
  <a href="https://github.com/UpDraft-Weather/updraft-weather.github.io/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/UpDraft-Weather/updraft-weather.github.io?style=flat-square&color=3ddcff"></a>
  <br>
  <a href="https://github.com/UpDraft-Weather/updraft-weather.github.io/actions/workflows/daily.yml"><img alt="Daily forecast" src="https://github.com/UpDraft-Weather/updraft-weather.github.io/actions/workflows/daily.yml/badge.svg"></a>
  <a href="https://github.com/UpDraft-Weather/updraft-weather.github.io/actions/workflows/alerts.yml"><img alt="Storm alerts" src="https://github.com/UpDraft-Weather/updraft-weather.github.io/actions/workflows/alerts.yml/badge.svg"></a>
  <a href="https://github.com/UpDraft-Weather/updraft-weather.github.io/actions/workflows/extras.yml"><img alt="Extra posts" src="https://github.com/UpDraft-Weather/updraft-weather.github.io/actions/workflows/extras.yml/badge.svg"></a>
  <a href="https://github.com/UpDraft-Weather/updraft-weather.github.io/actions/workflows/health.yml"><img alt="Health check" src="https://github.com/UpDraft-Weather/updraft-weather.github.io/actions/workflows/health.yml/badge.svg"></a>
</p>

<p align="center">
  <a href="https://updraft-weather.github.io">Website</a> ·
  <a href="https://updraft-weather.github.io/radar.html">Live radar</a> ·
  <a href="https://updraft-weather.github.io/app/">Get the app</a> ·
  <a href="https://www.facebook.com/UpDraftWeather1">Facebook</a> ·
  <a href="https://www.instagram.com/UpDraftWeather1/">Instagram</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

## What Updraft does

Every morning at 6:00 AM Central, Updraft reads the National Weather Service forecast for six Brazoria County
towns (Angleton, Lake Jackson, Freeport, West Columbia, Alvin and Pearland). It draws the day's forecast graphic,
posts it to Facebook and Instagram, sends it to phones and rebuilds the website. The rest of the day it watches for
warnings, follows rain on radar, and posts and alerts when something happens. Nobody has to run it.

<p align="center">
  <img src="https://updraft-weather.github.io/today.png" alt="Today's Updraft forecast graphic" width="420"><br>
  <sub><b>Today's graphic</b>: drawn live every morning from National Weather Service data</sub>
</p>

## Features

| | |
|---|---|
| ☀️ **Daily forecast** | 6 AM graphic for six towns: high and low, rain chance and amount, wind, rain in the last 24 hours, sunrise and sunset, active alerts and a 7-day outlook. Posted to Facebook, Instagram and the website. |
| ⚠️ **Storm alerts** | Checks the NWS every 3 minutes. New warnings and watches become an alert graphic and a push notification for the towns affected, plus an all-clear when they end. |
| ☔ **Rain near me** | Tracks rain on the Houston radar, works out where it is heading and alerts phones 15–45 minutes before it reaches their own spot (about 3 miles across). |
| 📡 **HD radar** | The nearest NWS radar's own high-resolution scans, drawn MyRadar-style with smooth contours. Storm-motion (velocity) view, national composite, rain totals, satellite and temperatures. |
| 📱 **Phone app** | A free installable web app with Today, Radar, Alerts, Fishing and More tabs, a step-by-step install guide and per-phone alert choices. |
| 🎣 **Fishing and marine** | Daily fishing report, weekend outlook, good-fishing alerts, tides and the Freeport marine forecast. |
| 🎬 **Reels and extra posts** | A daily Reel with a spoken forecast, plus an evening forecast, rain recap, weekend marine, tropical updates and a week in review. |
| 🕒 **Smart timing** | Each extra post goes out at the best time for that day's weather and for when the audience engages most. |
| 🩺 **Runs itself** | A health monitor opens a GitHub issue if anything breaks, a one-step pause switch, automatic sponsor spots and a weekly growth report. |

## How it works

```mermaid
flowchart LR
  subgraph Sources["Free data sources"]
    NWS["National Weather Service<br/>forecasts · alerts · gauges"]
    IEM["NWS radar via<br/>Iowa Environmental Mesonet"]
    OM["Open-Meteo<br/>hourly + marine"]
    NHC["National Hurricane Center"]
  end
  subgraph Actions["GitHub Actions (scheduled)"]
    D["Daily · 6 AM"]
    A["Storm + rain watch<br/>every 3 min"]
    X["Extra posts<br/>smart timing"]
    H["Health check<br/>every 2 h"]
  end
  subgraph Out["Where it goes"]
    FB["Facebook + Instagram"]
    WEB["Website + app<br/>GitHub Pages"]
    PUSH["Phone alerts<br/>OneSignal"]
  end
  NWS --> D & A & X
  IEM --> A
  OM --> D & X
  NHC --> X
  D --> FB & WEB & PUSH
  A --> FB & PUSH
  X --> FB & PUSH
  H -.-> ISSUE["GitHub issue<br/>if something breaks"]
```

Everything runs on free tiers: GitHub Actions and Pages, the Meta Graph API, OneSignal web push and public NOAA
and NWS data. There are no servers to maintain.

## Repository layout

| Path | What it is |
|---|---|
| `weather_post/main.py` | Daily graphic, captions, posting and the website build |
| `weather_post/alerts.py` | Storm-alert watch, alert graphics and all-clears |
| `weather_post/rainnow.py` | "Rain near me" radar nowcast and alerts |
| `weather_post/extras.py` · `timing.py` | Extra posts and the smart-timing planner |
| `weather_post/fishing.py` · `reel.py` | Fishing reports and the daily Reel |
| `weather_post/notify.py` | Phone notifications (OneSignal) |
| `weather_post/health.py` · `control.py` · `sponsors.py` | Health monitor, pause switch and sponsor spots |
| `web/` · `app/` | Website pages, radar and the phone app |
| `config.json` | Towns, posts, alert rules, brand and hashtags |
| `sponsors.json` | Sponsor spots (see the advertise page) |
| `status/` | What has been posted and learned, so nothing posts twice |
| `.github/workflows/` | The schedules: daily, alerts, extras, health and test runs |

## Operating it

The day-to-day guide covers secrets, test runs, the pause switch, sponsors and turning things on and off:
**[docs/OPERATIONS.md](docs/OPERATIONS.md)**.

The quick version:

- **Test without posting:** Actions → pick a workflow → *Run workflow*, and untick *Post to Facebook*.
- **Pause everything:** open an issue titled `pause`. Close it to resume.
- **Something broke?** The health check opens an issue titled *Updraft needs attention* and @-mentions the owner.

## Data and credits

Forecasts, alerts and observations come from the [National Weather Service](https://www.weather.gov/hgx). Radar
comes from NWS NEXRAD via the [Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu). Hourly and marine
data comes from [Open-Meteo](https://open-meteo.com), tropical outlooks from the
[National Hurricane Center](https://www.nhc.noaa.gov), and climate records from NOAA ACIS. Maps are by Esri and
OpenStreetMap contributors.

> **Updraft is an independent page, not an official source.** For warnings, always follow the National Weather
> Service, NOAA Weather Radio and local emergency officials.

<sub>© 2026 Updraft. All rights reserved.</sub>
