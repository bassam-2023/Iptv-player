# Beta checklist: the C++ build as your everyday app

Phase 9, step 2. These are the checks only you can make: what the 360 Hz screen, your ears and your real
account show. Everything a script can prove has already run on the build you're testing; the table at the
end says where, so you don't need to repeat it.

Tick a line when it behaves as it says. Note anything that doesn't, with the time it happened.

## How to run the beta

1. Close the Python app. The two share the "already running" guard, and your account allows one connection.
2. Start `cpp\dist\IPTVPlayer\IPTVPlayer.exe` from the worktree. Started like this it's the normal app: it
   signs in to your playlist and plays sound as your settings say. Your old shortcut with `--real-provider`
   still works; the switch now does nothing.
3. It uses the same profile files as Python: playlists, settings, favorites, history and the last channel.
4. Its log is `%LOCALAPPDATA%\IPTVPlayer\logs\iptv.log`, the same file Python writes. Crash reports go in the
   same folder.
5. Two speed-ups are on by default. If something looks wrong at start-up, try once with each turned off, in a
   Command Prompt:
   - `set IPTV_EARLY_WINDOW=0` then start the exe from that window: the main window waits for the sign-in
     before showing. Try it if the window appears blank, flickers, or appears behind the "Connecting" box.
   - `set IPTV_GL_PRELOAD=0` then start the exe: the graphics driver loads the usual way. Try it if the first
     start is slow, the window opens black, or the video never appears.
6. To go back to Python: close this one and start Python as usual. Nothing to copy or undo.
7. **Don't run the installer** (`dist\installer\IPTVPlayer-Setup-3.0.0.exe`) until you decide to switch. It
   replaces your installed Python app.

## Start-up and sign-in

- [ ] Start it: the window appears at once with the "Connecting to ..." box above it, then your last channel
      plays. No blank or white flash.
- [ ] The "Connecting" box sits centred over the window and goes away by itself once signed in.
- [ ] Start it with the network off: you get the app with a "can't reach the server" notice, not a crash.
      Turn the network on: it recovers, or "Reload channel" in the gear menu brings the channel back.
- [ ] A wrong password at start: open a Command Prompt and run `set APPDATA=%TEMP%\iptv-beta-empty`, then
      start the exe from it. It asks for a playlist. Enter your server and user with a wrong password: it
      says the login was refused, in plain words. Then the right password: it signs in and plays. Close it
      and delete that `iptv-beta-empty` folder. Your real profile isn't touched.

## Live TV

- [ ] Categories: every category of your provider, in its order, with its own names and channel counts.
- [ ] Scroll the category grid fast with the wheel, top to bottom: smooth at 360 Hz, no stutter or tearing.
- [ ] Open a category: the list starts at the top, with real logos, the programme on now and its progress.
- [ ] Scroll a long channel list fast while a channel plays beside it: smooth, and the video never stutters.
- [ ] Type in the filter: the list narrows as you type; Esc or clearing it brings everything back.
- [ ] Click a channel: it starts in about a second, with sound.
- [ ] Up and Down arrows switch channel: each starts quickly, and the old one's sound stops at once.
- [ ] Switch channels quickly 10 times in a row: it lands on the last one and plays it, with no leftover
      sound from another.
- [ ] Right-click a channel: add to and remove from Favorites; the star follows.
- [ ] A 4K or HDR channel: the gold 4K badge (and HDR) shows, colours look right (not washed out or too
      dark), and it plays without dropped frames.
- [ ] A channel that doesn't work: a clear "channel unavailable" message with a retry, never a silent black
      screen. If it has a backup feed, it switches and says "Switched to ...".
- [ ] A channel that freezes: after a few seconds it says it's retrying over HLS, and picks up again.
- [ ] Gear menu, "Use HLS (.m3u8) stream" on a channel: it reloads and still plays. Turn it off again.
- [ ] A channel with captions: gear menu, Subtitles lists them; turning one on shows text; Off hides it.
- [ ] A channel with more than one audio track: gear menu, Audio track switches the language.

## Playback and the on-screen controls

- [ ] Move the mouse over the video: the controls and the now-playing card fade in; still, they hide again.
- [ ] Space pauses and resumes; M mutes and unmutes; + and - change the volume; the controls follow.
- [ ] The now-playing card: logo, name, programme, times and progress are right for the channel.
- [ ] Shadows under the controls and the card look soft over a bright picture, with no dark boxes.
- [ ] Leave a channel playing for an hour or more: it keeps playing, sound in sync, nothing piles up.
- [ ] Turn the network off for 20 seconds while a channel plays: a reconnect notice, then it plays again
      on its own once the network is back.

## Fullscreen and Picture-in-Picture

- [ ] F, double-click the video, or the button: fullscreen with no flicker; Esc or F comes back.
- [ ] P: a small always-on-top window you can move and resize by its corner; P or Esc brings it back.
- [ ] Fullscreen to PiP and back during playback: no flash, no black frame that stays, sound continues.
- [ ] Title bar: drag moves the window; double-click maximizes and restores; the three buttons work.
- [ ] Snap the window to a screen half (drag to the edge, or Win + arrow keys): it fits and repaints.
- [ ] Resize from every edge and corner: the layout follows and the video keeps its shape.
- [ ] If you have a second monitor or a different scaling (125%, 150%): move the window there; text and
      icons stay crisp and the right size, fullscreen fills that monitor.

## Home

- [ ] The hero shows what's on now on your channel; "Watch live" plays it.
- [ ] Continue watching, Your favorites and More channels show your real channels and logos.
- [ ] The mouse wheel over a row scrolls the page; Shift+wheel or a tilt-wheel slides the row sideways.
- [ ] Row arrows appear on hover and page the row; "See all" opens the full list.
- [ ] Fold the sidebar and unfold it: a smooth slide on every page; the page fades smoothly between pages.

## Favorites and Search

- [ ] Favorites lists your favorites with logos; click plays; removing one takes it off at once.
- [ ] Search: typing finds channels as you type, including Arabic or other non-Latin names, laid out
      left to right. Enter plays the first result.
- [ ] Hover over buttons: tooltips are rounded dark cards, no black corners.

## Guide

- [ ] The Guide (Home hero, "Guide"): the right programmes at the right times for your channels.
- [ ] Scroll it up and down and sideways: smooth, no blank rows that stay blank.
- [ ] The red now-line sits at the current time; "Now" and the arrows move the window by an hour.

## Settings

- [ ] Prefer HLS and Low latency switch on and off, and stay that way after a restart.
- [ ] The decoder pill says the GPU is decoding while a channel plays.
- [ ] Change the accent colour: the app recolours at once; after a restart, every icon has it too.
- [ ] The account card shows your playlist's status and expiry date, as Python did.

## Playlists (profiles)

- [ ] The profile chip on Home: switch to another playlist and back. Each keeps its own favorites and history.
- [ ] Edit account info: the dialog shows your details; Cancel changes nothing.
- [ ] "Add playlist" with a wrong password: refused with a message, nothing added after Cancel.

## Updates

- [ ] Settings, "Check for updates": a short message, no crash, nothing downloads. The public update feed
      isn't set up yet, so it can't find one.

## Closing and reopening

- [ ] Close with the X while a channel plays: the window and the sound go at once; no "not responding".
- [ ] Start it again: same category, same channel playing, same volume and mute.
- [ ] Close it and start the Python app: it opens on the same channel with the favorites you changed.
- [ ] After a few days, the log has no crash reports you didn't see happen.

## If a channel won't play

The build ships a small libmpv with only the codecs your provider has used. If a channel plays in Python but
not here (no picture, no sound, or "The stream contained no playable audio or video"):

1. Note the channel's name and the time.
2. Build the package with the full, stock libmpv, from the worktree's `cpp` folder:

   ```
   python tools/package.py --stock-libmpv
   ```

   then start `cpp\dist\IPTVPlayer\IPTVPlayer.exe` again and try the same channel.
3. Send me the lines of `%LOCALAPPDATA%\IPTVPlayer\logs\iptv.log` from that channel's start to the error
   (they name the codec), and whether the stock build plays it. Remove your server's address, username and
   password from them first if any appear; the app doesn't log credentials, but check.

`python tools/package.py` without the switch goes back to the small one.

## Already proven by automated checks

You don't need to repeat these by hand. Each runs hidden and muted, against a stand-in server on this PC.

| Area | What's checked | Check |
|---|---|---|
| Sign-in | 39 start-up cases (first run, wrong password, expired, connection limit, no server), the same as Python | `cpp/tests/compat/signin_flows.py` |
| Start-up speed | window and first frame against Python | `tools/perf/exe_startup.py` |
| Your files | favorites, history, settings and playlists read and written the same as Python, both ways, on a copy of your profile | `cpp/tests/compat/two_way.py` |
| Every page's look | 51 states of every page, pixel for pixel against Python; shared widgets and dialogs | `cpp/tests/compat/app_shots.py`, `widget_shots.py` |
| Smoothness | frame rates of every scroll and animation against Python | `cpp/tests/compat/scroll_gate.py` |
| Resume | the last channel plays after a restart, whichever category was open | `cpp/tests/compat/resume_checks.py` |
| One copy at a time, missing files, test safety | second start refused, missing libmpv or fonts reported, tests never reach a real server | `cpp/tests/compat/shell_checks.py` |
| Player | 4K HEVC with no dropped frames, the stuck-stream watchdog, channel-switch speed, the overlays over video | `cpp/tests/compat/player_checks.py` |
| Codecs | every kept codec and format plays on the small libmpv as on the stock one | `cpp/tests/compat/decode_checks.py` |
| Requests | a failed channel asks the server only as often as it should | `cpp/tests/compat/request_checks.py` |
| The rest | config, the provider client, updates, logging, crash reports, the pages' logic | `iptv_tests`, `iptv_bench check` |
