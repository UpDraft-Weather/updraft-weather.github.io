# Changelog

Every release of Updraft, newest first. Each one is also on the
[Releases page](https://github.com/UpDraft-Weather/updraft-weather.github.io/releases).

## v2.2.0: HD radar and rain near me (2026-12-20)

**New**
- **Rain near me:** phones get an alert 15–45 minutes before rain reaches their own spot. It tracks rain on the
  Houston radar, works out which way it is moving and alerts the areas (about 3 miles across) in its path. Heavy
  rain gets its own alert. It stays quiet 10 PM–6 AM unless the rain is heavy.
- **HD local radar:** the nearest NWS radar's own high-resolution scans replace the national composite. It
  switches radars automatically as you move the map.
- **MyRadar-style drawing:** radar colors are read back to their real values and redrawn with smooth, crisp
  contours, a new color scale and no clutter or tile seams.
- **Storm motion view:** storm-relative velocity from the local radar.
- **Install guide:** step-by-step pictures matched to your phone and browser (iOS 26 Safari, older iPhones, iPad,
  Chrome, Android, and links opened inside Instagram or Facebook), with an arrow pointing at the real button.
- **Notification setup:** a full-screen screen on the first open of the app, with towns, topics, a success
  screen and steps for when notifications are blocked.
- **Rain alerts test** workflow, for a dry run at any time.

**Fixed**
- Phones that had been reinstalled lost their alert choices and stopped getting notifications. The app now
  re-saves them every time it opens.

## v2.1.0: Smart timing and runs itself (2026-12-19)

**New**
- **Smart timing:** each extra post goes out at the best time for the day's weather and for when the audience
  engages most. It learns from past posts and keeps trying new times.
- **Health monitor:** checks every 2 hours and opens a GitHub issue that @-mentions the owner if anything breaks.
- **Pause switch:** open an issue titled `pause` to stop all posting.
- **Sponsor spots:** sponsors rotate on graphics, captions, the website and the app, with an advertise page.
- **Weekly report:** follower and phone counts every Sunday.

**Fixed**
- Duplicate morning posts: only one run can now claim each day.
- The 7-day forecast card's height and row alignment, and long day names on phones.

## v2.0.0: Full website and professional radar (2026-12-18)

**New**
- Full multi-page website: forecast, radar and maps, severe weather, hurricanes, fishing and marine,
  climate, forecast discussion and a forecast report card.
- Professional radar with real timestamps, a timeline, base maps, a legend and tap-for-conditions.
- Rain totals, satellite and temperature map layers.
- The app gets Radar, Alerts and More tabs, matching headers and shared location.

**Improved**
- Speed: the live radar frame loads first, requests are shared and cached, graphics are served as WebP, and the
  app caches for offline use.

## v1.4.0: Instagram, Reels and fishing (2026-12-15)

**New**
- Posts go to Instagram as well as Facebook.
- Daily Reel with a spoken forecast and original music.
- **Updraft Fishing:** daily fishing report, weekend outlook, a Fishing tab in the app and good-fishing alerts.
- Storm alerts are checked every 3 minutes.

## v1.3.0: Extra posts (2026-12-14)

**New**
- Evening "tomorrow" forecast, rain recap, weekend marine forecast, week in review and tropical updates.
- All-clear posts when an alert ends.

## v1.2.0: Updraft app and phone notifications (2026-12-14)

**New**
- Free installable app for iPhone and Android: hourly and 7-day forecast, rain totals and live radar.
- Phone notifications through OneSignal for storm alerts and the 6 AM forecast, with town choices.
- Install prompt and a test-notification workflow.

## v1.1.0: Storm alerts and rain totals (2026-12-14)

**New**
- Storm alerts: NWS warnings and watches for the six towns become an alert graphic and a post.
- Rain totals: expected rain amounts and rain measured in the last 24 hours on the daily graphic.
- Feels-like temperature, wind gusts, sunrise and sunset.

## v1.0.0: Launch (2026-12-11)

**New**
- Daily forecast graphic for Angleton, Lake Jackson, Freeport, West Columbia, Alvin and Pearland, built from the
  National Weather Service forecast.
- Posts automatically to the Updraft Facebook page every morning.
- Website at updraft-weather.github.io, rebuilt every day.
