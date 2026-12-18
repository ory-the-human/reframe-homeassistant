# reframe for Home Assistant

A Home Assistant integration for [reframe](https://github.com/ory-the-human/reframe), the
self-hosted photo frame server. It shows each frame as a device, with what it shows now, its
screen, brightness, album and slideshow settings, and the server's syncs and updates.

Frames never depend on Home Assistant: reframe runs them on its own, and this integration is one
more way in. Frames are added and removed in reframe; Home Assistant follows within seconds.

## Requirements

- reframe **0.1.9** or later (the first release with API tokens and a server id).
- Home Assistant **2026.10** or later.
- For the screen, brightness and slideshow controls: kiosk frames on agent **0.5.0** or later.
  Older frames get the rest; the controls appear by themselves once the frame updates.
- For Home Assistant frames (the [reframe frame card](#the-reframe-frame-card) on a dashboard):
  reframe **0.2.0** or later.

## Install

### With HACS

1. In HACS, open the menu (⋮) → **Custom repositories**.
2. Add `https://github.com/ory-the-human/reframe-homeassistant` with the type **Integration**.
3. Find **reframe** in HACS, download it, and restart Home Assistant.

### By hand

Copy `custom_components/reframe` into your Home Assistant's `config/custom_components/`, then
restart Home Assistant.

## Set up

1. In reframe, open **Settings → API tokens** and make a token named, say, "Home Assistant"
   (or run `reframe token create "Home Assistant"` on the server). Copy it: it starts with
   `rf_` and is shown only once.
2. In Home Assistant, reframe servers on your network show up under **Settings → Devices &
   services → Discovered**. Click **Add** and paste the token.

   Not discovered? (Discovery needs host networking when reframe runs in Docker, and is off
   with `DISCOVERY=0`.) Click **Add integration → reframe** and enter the server's address, like
   `http://192.168.1.10:1992`, and the token.

A server without a password (`WEB_PASSWORD`) needs no token; leave the field empty.

If the token is revoked, Home Assistant asks for a new one (**Reconfigure** on the integration
also changes the address or token). The integration knows a server by its id, so a server that
moves to a new address, or is restored from a backup on new hardware, stays the same server.

## Devices and entities

One device for the server, and one per frame below it. Entities appear only for what the server
and the frame report, so a browser slideshow gets fewer than a kiosk frame.

### Server

| Entity | What it is |
|---|---|
| Sync albums (button) | Syncs every album now. |
| Syncing (binary sensor) | On while a sync runs. |
| Sync problem (binary sensor) | On when the last sync had an error or a frame failed; `error` attribute. |
| Last sync (sensor) | When the last sync finished; `error`, `frames` and `frames_failed` attributes. |
| Frame agent (update) | The agent release kiosk frames run. **Install** approves a newer release when it works with this server. |
| Server (update) | reframe's own version and whether a newer one is out. Update reframe itself the way you installed it. |

### Every frame

| Entity | What it is |
|---|---|
| Album (select) | **Every album** or one album. A frame showing several albums shows no option (the `albums` attribute lists them); picking one shows only that album. |
| Status (sensor) | `ok`, `warn`, `error` or `off`, as the frame's card in reframe; `text` attribute. |
| Photos (sensor) | Files on the frame after the last sync. |

### Browser and kiosk frames: slideshow settings

All are config entities. Each has a `follows_server_default` attribute: true while the frame
follows the server's default (Settings → Frame defaults in reframe), false when it has its own.

| Entity | What it is |
|---|---|
| Slideshow interval (number) | How long each photo shows, in seconds. |
| Layout (select) | Two photos together when they fit, or one at a time. |
| Orientation (select) | Follow the screen, or landscape or portrait, either way up. |
| Space around photos (select) | A blurred copy of the photo, or black. |
| Shuffle (switch) | Photos in random order. |
| Show date taken (switch) | The date under each photo. |
| Use server defaults for display settings (button) | Drops the frame's own slideshow and screen settings, so it follows the server's defaults again. Albums and brightness stay. |

### Home Assistant frames

A Home Assistant frame (kind `ha`) is a slideshow a card on a Home Assistant dashboard shows.
It gets the album select, the slideshow settings above, *Status* and *Photos*, and:

| Entity | What it is |
|---|---|
| *Frame name* (media player) | The slideshow on every card showing the frame: play, pause, next, previous. Playing, paused, or idle when no card shows it. |
| Showing (sensor) | On how many screens a card shows the frame now; `last_seen` attribute, the last check-in from a card. 0 when no card has shown it for 3 minutes. |
| Now showing (image) | The photo the most recently checked-in card shows (a still for a video). |

Not being on a screen is normal for these frames: *Status* is then `off` ("Not on screen"), never
a warning, and the device stays available.

### The reframe frame card

The integration brings a dashboard card that plays a Home Assistant frame's slideshow, with the
frame's albums and settings from reframe: crossfades, photo pairs, orientation, space around
photos, the date taken, and videos. Nothing to add in HACS or under Resources: the card is there
once the integration is set up (reload the browser after installing or updating). It needs
reframe 0.2.0 or later; on an older server it says to update reframe.

1. Edit a dashboard and click **Add card → reframe frame**.
2. Pick a frame. The list shows only Home Assistant frames, grouped by server when you have more
   than one.
3. Or pick **New frame…**: give it a name and, if reframe has albums, choose the album it shows
   (**Every album** by default), then **Add frame**. The integration adds the frame in reframe,
   its device appears in Home Assistant, and the card shows it. Adding a frame needs an
   administrator.

In YAML:

```yaml
type: custom:reframe-frame-card
entry_id: 01JXYZ...      # the reframe server's config entry
frame_id: f-4a4a4a
aspect_ratio: "16:9"     # optional; like "4:3" or "1.5"
```

The card keeps its aspect ratio (16:9 unless set) in a masonry view and fills its space in a
panel view or a section with a set height. While the card is
on screen it checks in with reframe every minute and when the photo changes, so the frame's
*Showing* sensor counts it; a browser tab in the background doesn't count. If the frame is
removed from reframe or reframe can't be reached, the card says so and keeps trying.

Every card showing a frame shows the same photo at the same time: reframe keeps a timeline for
the frame, and each card follows it by the clock. Pausing or moving the slideshow, from the
frame's media player, from reframe, or by swiping left or right on any card, moves every card
at once. A card on a hidden tab or dashboard stops, and picks up where the timeline is when it's
back. Needs reframe 0.2.0.

### Kiosk frames

| Entity | What it is | Needs |
|---|---|---|
| *Frame name* (media player) | The slideshow: play, pause, next, previous. Playing, paused, or off while the screen is off. Its picture is the photo on screen. | slideshow control |
| Now showing (image) | The photo on screen (a still for a video). | slideshow control |
| Last screenshot (image, diagnostic) | The frame's last screenshot. | |
| Take screenshot (button, diagnostic) | Asks for a new screenshot; it arrives in a few seconds. | |
| Restart (button, config) | Reboots the frame. | |
| Screen (switch) | Turns the screen on or off until the schedule next switches it. | agent 0.5.0 |
| Follow schedule (switch) | On while the night schedule and the room's light decide the screen. Off, the frame ignores both and the screen stays as it is until you change it or turn this back on. | agent 0.5.0 |
| Screen brightness (number) | 1–100 %. Setting it fixes the brightness. | agent 0.5.0 |
| Automatic brightness (switch, config) | On while the frame sets its brightness from the room's light; off while the brightness is fixed. | agent 0.5.0 |
| Video sound (switch, config) | Videos play with sound. | |
| Volume (number, config) | The slideshow's volume, 0–100 %. | |
| Turn off at night (switch, config) | The screen is off between *Screen off at* and *Screen on at*. | |
| Screen off at, Screen on at (times, config) | The night, in the frame's time zone. | |
| Turn off when dark (switch, config) | The screen is off while the room is dark; a touch wakes it for 5 minutes. | |
| Dark below (number, config) | The room counts as dark below this many lux. | |
| Dark for at least (number, config) | Seconds of dark before the screen turns off. | |
| Screen status (sensor) | The screen as reframe describes it, like *Off for the night until 07:00* or *On: set by you until 20:30*. Its `reason` attribute is what decided it: `schedule`, `on`, `dark`, `touch`, `hold` (set by you) or `manual` (not following the schedule). | |
| Illuminance (sensor) | The room light in lux, from frames with a light sensor. | |
| Online (binary sensor, diagnostic) | Off after 3 minutes without a report. | |
| Last seen (sensor, diagnostic) | The frame's last report. | |
| *Name* temperature (sensors, diagnostic) | One per sensor the frame reports, like CPU. | |
| Address (sensor, diagnostic) | The frame's IP address. | |

**The screen switch.** Turning it on or off keeps the screen that way until the schedule next
switches it. It doesn't change *Follow schedule*: while the frame isn't following the schedule,
the screen stays as you set it until you change it again or turn *Follow schedule* back on. The
switch shows the screen as the frame reports it; right after you change it, it shows the new
state until the frame applies it, a few seconds later. A touch still wakes a screen set off for
5 minutes, and the switch then shows it on. The `held` attribute is true while the screen is set
by you, and `held_until` says until when, if there's an end time.

**Follow schedule.** Turning it off leaves the screen as it is and stops the night schedule and
the room's light from switching it. Turning it on again lets them decide at once, and ends
anything set with the Screen switch.

**Brightness.** With *Automatic brightness* on, the frame sets its brightness from the room's
light, and *Screen brightness* shows the brightness it last reported. Moving the slider fixes
the brightness and turns *Automatic brightness* off. Turning *Automatic brightness* off fixes the
brightness the frame has now (50 % if it hasn't reported one). The switch shows the mode the
frame reports, so it's off if someone fixed the brightness on the frame itself; turning it on
then makes the frame automatic again. Its `setting_automatic` attribute is what reframe asks for.

**Server defaults.** A frame either follows the server's default for a setting or has its own.
Changing a setting here gives the frame its own value; choosing the server's default value makes
it follow the default again (that's how reframe stores it). *Use server defaults for display
settings* sets all of them back at once.

**The night.** Turning *Turn off at night* off keeps its hours in reframe, so turning it on
again, here or on the frame's page, brings them back. Setting a time while the night is off
keeps it off, with the new hours. A frame that never had a night starts from the server's default
night, or 23:00 to 07:00.

### Action: `reframe.hold_screen`

To set the screen on or off until a time or for a while, target a frame's **Screen** switch:

```yaml
action: reframe.hold_screen
target:
  entity_id: switch.kitchen_screen
data:
  "on": false
  duration: "01:30:00"   # or until: "2026-12-24 07:00:00"; neither = until the schedule switches
```

### Action: `reframe.add_frame`

Adds a Home Assistant frame in reframe and returns its id once its device is in Home Assistant.
It needs an administrator: a call from any other user is refused.

```yaml
action: reframe.add_frame
data:
  config_entry_id: 01JXYZ...   # the reframe server
  name: Living room
  album: Family                # optional, by name or id; without it the frame shows every album
response_variable: added       # added.frame_id
```

## How it works

The integration asks the server for `GET /api/v1/state` every 10 seconds, sending the last ETag,
so an unchanged state costs a bare 304. After any action it looks again at once and a few seconds
later, since frames apply changes within about 5 seconds. There's no MQTT and nothing runs on the
frames for Home Assistant.

Frames removed in reframe lose their device in Home Assistant. A frame's device can't be deleted
from Home Assistant while the frame is still in reframe.

Home Assistant frames are played by the dashboard card, which never talks to reframe itself: the
integration passes the playlist, photos and videos (with range requests) and check-ins through
views under `/api/reframe/`, behind Home Assistant's login, and the card loads the photos and
videos from paths Home Assistant signs for an hour. reframe's slideshow engine (the same code
reframe's own slideshow page runs) ships inside the integration, a copy from the reframe release
it's made for; nothing the card runs comes from the reframe server. The card and the engine are
served from `/reframe_static/`, and the integration adds the card to every dashboard. So reframe's
address, token and frame keys never reach the browser, and an `https` dashboard has no mixed
content.

**Diagnostics** (the integration's ⋮ menu) download the server's last state, with the token and
the frames' slideshow keys taken out.

## Development

```sh
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/python -m pytest
```

The tests run against a fake reframe server (see `tests/conftest.py` and `tests/fixtures/`),
modelled on reframe's `docs/api.md`. The card is plain JavaScript with no build step
(`custom_components/reframe/frontend/`); with Node.js installed, the tests also run its tests in
`tests/js/` (`node --test tests/js/card.test.mjs`).

## License

See [LICENSE](LICENSE). reframe isn't affiliated with or endorsed by Home Assistant.
