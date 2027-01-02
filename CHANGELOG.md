# macenc changelog

Every change raises the version: big features raise the middle number, fixes the last.

## 1.70.3 – 2027-01-01
- **Fixed: many FLAC songs were never encoded.** macenc misread their length and
  took them for songs that can't get smaller. They are now judged properly, so the
  next music scan may queue a lot of them. To keep your FLACs as they are, turn off
  Encode music (Settings → Encoding → Music) before you update.

## 1.70.2 – 2027-01-01
- **Fixed: the music scan kept a processor core busy.** Every 10 minutes it opened
  every song in the library again, even finished ones. It now opens only songs it
  hasn't looked at yet, and remembers the ones it left alone until the song or your
  music settings change. New music is still found every 10 minutes.

## 1.70.1 – 2027-01-01
- **Made for your phone.** Home, Movies, TV and Music now sit in a bar along the
  bottom of the screen, and More opens every other page. Before, most pages were
  hidden off the side of the tab row. The top bar is one slim row instead of three.
- **Settings fit the screen** on phones: small buttons for the sections, and
  Electricity and Security no longer run off the side.
- Movie cards give the text more room, buttons are easier to tap, and iPhones
  no longer zoom in when you tap a field. Computers look the same as before.

## 1.70.0 – 2027-01-01
- **Movie night.** Can't decide? Say how long you have, who's watching and your
  mood, and macenc picks three movies you already own, with posters, scores,
  trailers and the time each one would end. "Surprise me" picks just one.
  Movies you watch or have seen stay out of the draw. Needs Radarr.

## 1.69.0 – 2026-12-31
- **Library check-up.** A new tab with three answers: when each drive will be
  full, which videos no longer play properly, and which movies or episodes you
  have twice. It plays a few seconds of every video in the background, one at a
  time at the lowest priority. It only reads videos and deletes nothing.
- **Worth another try.** Videos macenc gave up on that turn out to play fine can
  be queued again with one click.
- **Fixed:** the list of skipped files could hold thousands of lines without a
  file, left from the first day of music support. They are removed, and a
  worker can't write them any more.

## 1.68.0 – 2026-12-31
- **Smart pause.** Encoding can make way while a game runs, or while another
  app (local AI, rendering) works the same graphics card, and carries on by
  itself a few minutes later. It works on this PC and on your other PCs, and
  you can add programs of your own. Home says why encoding waits, and "Encode
  anyway" ignores it for two hours. Settings → GPUs & machines → Smart pause.
  New installs start with it on; existing ones switch it on there.

## 1.67.0 – 2026-12-31
- **Key warnings.** When Plex, Radarr, Sonarr, Lidarr or Bazarr stops accepting
  macenc's key, Home says so in plain words, with a button to the right
  settings. The bell gets it once too, and once more when it works again. It
  also spots another app's key pasted by mistake, a wrong address, and an app
  that isn't running.
- **Test buttons for Bazarr and Lidarr** check the key before you save it. The
  Radarr / Sonarr and Plex tests now explain what's wrong.
- **Corrected:** macenc said Bazarr re-syncs subtitles after an encode. It only
  tells Bazarr to look at the title again; subtitle timing isn't changed.
- **Fixed:** pop-up messages were hard to read in the light theme.

## 1.66.0 – 2026-12-31
- **Simple view.** One friendly page: the space you've saved, what macenc is
  doing, Start/Pause, and one picture choice (Best picture, Balanced, Smallest
  files). "Advanced" in the top bar brings the full dashboard back, and
  "Simple view" switches to it. New installs start with it; existing ones
  keep the full dashboard.
- **Try it first.** macenc shrinks three small files, shows before and after
  pictures, and asks if you're happy. Until you answer, nothing else is
  encoded, and the originals are always kept so Undo can put them back.
- **Keep originals is on for new installs** (14 days), so an encode can be
  undone. Existing installs keep their setting.

## 1.65.0 – 2026-12-31
- **Moved videos are followed.** When a video moves to another watch folder
  (say, a show gets a new folder in Sonarr), macenc now recognises it by its
  name and exact size and updates its records. Moved files no longer count as
  deleted, so a big move doesn't hold back the clean-up, and files macenc
  already encoded aren't offered for encoding again. Files on an unmounted
  drive are still never touched, and if two copies match, nothing is changed.

## 1.64.0 – 2026-12-23
- **Cloud backups can be restored.** The Cloud backup card now lists the
  backups in the cloud; Download puts one in the local backup folder (checked
  on arrival), where the existing Verify → Restore flow takes over. Restoring
  still needs a safety copy and typing RESTORE.

## 1.63.0 – 2026-12-23
- **General settings are now in tabs.** Like Encoding, General is split into
  App, Backup, Cloud backup, Access and Appearance, plus an All tab for
  anything else. Your last sub-tab is remembered, and links into a card
  (like Cloud backup's setup steps) open the right tab.

## 1.62.1 – 2026-12-23
- **No shared client IDs anywhere.** Provider files can no longer declare a
  built-in client ID at all: every install pastes its own Google Client ID
  and secret in Settings. No shared quotas, privacy or verification
  responsibility for the maintainer.

## 1.62.0 – 2026-12-23
- **Cloud backup: every install uses its own Google client.** Paste your own
  Client ID, Client secret and Redirect URI in Settings → General → Cloud
  backup, click Save, then Connect. The built-in / environment-variable
  client support from 1.61.0–1.61.1 is removed, so no shared app or secret
  is shipped with macenc.

## 1.61.1 – 2026-12-23
- **Cloud backup: the built-in client ID can come from the server environment
  too** (`MACENC_GOOGLE_CLIENT_ID`), so the maintainer's own Google app never
  has to be committed in the provider file. Downstream installs get no
  client ID at all and paste their own, as before.

## 1.61.0 – 2026-12-23
- **Cloud backup can be sign-in only.** When a built-in Google client ID is
  set in the provider file, the client secret is taken from the server-side
  `MACENC_GOOGLE_CLIENT_SECRET` environment variable (never committed) and
  the redirect URI is derived from the address you connect from. The card
  then shows just "Connect Google Drive" — no Client ID, secret or
  Redirect URI fields to fill. Installs without a built-in client still paste
  their own, as before.

## 1.60.2 – 2026-12-23
- **Cloud backup: the Connect Google Drive button is always visible now.**
  It was hidden until the Client ID, secret and Redirect URI were set, so
  there was nothing to click. It now shows at all times (until connected);
  clicking it before the fields are saved points straight at the setup
  steps instead of erroring.

## 1.60.1 – 2026-12-23
- **Cloud backup shows "Reconnect" when Google refuses the saved sign-in**
  (revoked or expired). The card now says so and offers Connect again,
  instead of still showing Connected while nightly uploads fail. A network
  hiccup no longer counts as a revoked sign-in.

## 1.60.0 – 2026-12-23
- **Cloud backup connects the familiar way again.** Connect takes you to
  Google's sign-in page, Google sends you back to macenc, and the card shows
  Connected — like connecting an account anywhere else. This uses a "Web
  application" OAuth client (client ID + client secret + the redirect URI
  registered in the Google Cloud Console), so the card shows the setup steps
  until all three are pasted in. The device-code flow stays in
  `cloud_backup.py` for providers that use it, but Google no longer uses it.

## 1.59.0 – 2026-12-23
- **Cloud backup no longer dead-ends without a client ID.** The Settings
  card now shows the one-time setup steps (with a direct link to the
  Google Cloud Console Credentials page) and hides Connect until a client
  ID is pasted in and saved. Providers declare their own setup steps in
  `cloud_providers/<id>.py` (`setup_url` / `setup_steps`), so a future
  service brings its own instructions.

## 1.58.0 – 2026-12-23
- **Cloud providers are now drop-in files.** Each service lives in its own
  file in `cloud_providers/` (Google Drive moved out of `cloud_backup.py`
  into `cloud_providers/google.py`), and `cloud_backup.py` discovers them at
  start-up. Adding a future service (Dropbox, OneDrive, …) means copying
  `cloud_providers/_template.py`, filling in its endpoints and
  `upload_file()`, and dropping it in — the Settings drop-down, Connect,
  nightly upload and keep-count follow automatically, with no edits to
  `cloud_backup.py` or the feature. A provider file that fails to load is
  skipped instead of stopping macenc.

## 1.57.0 – 2026-12-23
- **Cloud backup is now one click.** Connect uses Google's device flow: it
  shows a short code, you type it in at google.com/device, and macenc checks
  every 30 seconds until it's connected. No redirect, no callback, and no
  client secret or redirect URI any more: a "TV and Limited Input device"
  client is a public client, so only a client ID is needed (the built-in one
  when set, or paste your own). The old web-server login and its
  client-secret / redirect-URI fields are gone. The Google project behind
  the built-in ID still has to be created once by the maintainer (Drive API
  enabled, consent screen published); until then, paste your own client ID.

## 1.56.0 – 2026-12-23
- **Cloud backup.** Settings → General → Cloud backup adds a service drop-down
  (Google Drive first), its own on/off switch beside the local backup, and
  Connect / Upload now / Disconnect buttons. When on, one backup is uploaded
  every night at the local backup's time, keeping only the newest N; the
  local backup keeps its own switch and folder. Google is asked only for the
  `drive.file` scope (files macenc creates), tokens are saved mode 600 and are
  never put in a backup archive. Set up once in the Google Cloud Console:
  enable the Drive API, make an OAuth 2.0 web client, and add the redirect
  URI shown in the card exactly. No new packages: the OAuth 2.0 + upload work
  is `cloud_backup.py`, standard library only, and is written so other apps
  can reuse it by registering their own provider.

## 1.55.0 – 2026-12-23
- **Encode preview.** A new Preview tab shows what macenc would do with one file — encode,
  audio-only or skip (and why), the CQ and bitrate cap, and which audio and subtitle tracks
  it would keep — before any GPU time is spent. The verdict comes from `check.py` itself and the
  CQ/cap from the same command `encode.sh` uses, so the preview can't drift from the real encode.
  Read-only: nothing is encoded, queued or changed.

## 1.54.2 – 2026-12-22
- Developer docs are now one short file, `AGENTS.md`, instead of the `docs/` folder. No change to the app.

## 1.54.1 – 2026-12-22
- Fix: the dashboard's "Watch folder missing or empty (drive not mounted?)" warning
  flagged healthy folders. `full_rescan()` only walks video files, so music folders
  could never match its `found` list, and an empty overflow root folder
  (`/mnt/media2/radarr`) looked like an unmounted drive. A folder is now flagged
  only when it is missing, or empty on the root filesystem (its mountpoint with no
  drive behind it). Empty folders on mounted drives are fine.

## 1.54.0 – 2026-12-21
- **CSP hardening.** The dashboard's inline script and styles are now external files
  (`web/app-head.js`, `web/app.js`, `web/app.css`, served pre-login like the brand
  files), so the Content-Security-Policy no longer allows inline scripts
  (`script-src 'self'`, plus `object-src 'none'` and `base-uri 'self'`). Inline
  image `onerror` handlers became `data-onerror` handled by one capture-phase
  listener in `app.js`; the Privacy/Cookies/Terms page's script was extracted
  the same way. Inline `style=` attributes are still used all over the page, so
  `style-src` keeps `'unsafe-inline'` for now.

## 1.53.0 – 2026-12-21
- **Tests and CI.** A stdlib `unittest` suite (`tests/test_macenc.py`, 13 tests) covers the
  risky logic: music downmix, quarantine and `pick()`, backup verify, the Secure-cookie
  proxy rule, scrypt upgrade, SSH-key location, temp-guard thresholds and the audit log.
  GitHub Actions runs `py_compile`, `bash -n` and the tests on every push and pull request.
  No new dependencies.

## 1.52.0 – 2026-12-21
- **Audit log.** A new tab records dashboard actions — settings saved (sections only), workers
  started/stopped, password and 2FA changes, machines, quarantine retries, backup restores and
  updates — in `macenc.db`. Names and ids only; never secrets.

## 1.51.0 – 2026-12-21
- **Disk-aware pause.** Workers now check the temp folder before starting a new encode and
  idle instead when free space drops below 20 GB (Settings → GPUs & machines → Temp space),
  resuming at 30 GB. A file already encoding is never interrupted, so encodes stop failing
  halfway through on a full temp drive.

## 1.50.1 – 2026-12-21
- Fix: verifying a truncated backup crashed with an uncaught `EOFError` instead of
  reporting “can't unpack it”. Verification now reports every bad archive as a problem.

## 1.50.0 – 2026-12-21
- **Backup verify & restore.** New **Backups** tab: verify any backup (database integrity,
  settings/login parse, safe extraction) and restore one from the dashboard — it verifies first,
  saves a pre-restore safety copy, refuses while a worker runs, then restarts the dashboard.
  `mediaenc doctor` now checks the newest backup too.

## 1.49.0 – 2026-12-21
- **Failure quarantine with optional re-download.** A file that keeps failing ffmpeg is now
  retried up to 3 times (Settings → Encoding → Quarantine), then quarantined: workers leave it
  alone until it changes on disk, and the new **Quarantine** tab lists it with the reason and a
  Retry button. With the new switch on, quarantine also deletes the bad file through Radarr
  (whole movie) or Sonarr (that one episode file), re-monitors it and starts a search, so a
  fresh download replaces it. The switch is **off by default** — quarantined files are kept
  until you turn it on. Music/Lidarr files are quarantined only (no clean per-file delete).

## 1.48.8 – 2026-12-21
- **Logins survive a dashboard restart.** Sessions now live in `macenc.db` (only a hash of
  each token, with its expiry) instead of memory. Restarting or updating macenc no longer
  logs you out everywhere.

## 1.48.7 – 2026-12-21
- **Password hashes are stronger, with no reset needed.** New hashes use scrypt at
  2¹⁷ (was 2¹⁴). Existing accounts verify at their old cost and are silently rehashed
  at the new cost on their next successful login or password change.

## 1.48.6 – 2026-12-21
- **`encode.log` rotates.** It now moves to `encode.log.1` at 20 MB (one old copy kept),
  the same convention as the security logs. It used to grow without limit.

## 1.48.5 – 2026-12-21
- **Session cookies are only marked Secure when they really came over HTTPS.** The
  `Secure` flag used to follow any client's `X-Forwarded-Proto` header, including a direct
  connection. It now counts only when the connection comes from a trusted proxy
  (Settings → Security, the same rule used for visitor IPs), so Caddy/Cloudflare sessions
  are unchanged and direct HTTP logins can't claim to be HTTPS.

## 1.48.4 – 2026-12-21
- **Self-update unpacks release tarballs safely.** Downloads are now extracted with Python's
  `tarfile` using the `data` filter, which rejects absolute paths, `../` members, device
  files and links escaping the staging folder — instead of a bare `tar -xzf`. The version and
  required-file checks still run afterwards.

## 1.48.3 – 2026-12-21
- **Remote-machine SSH keys are locked to where SSH keys belong.** A machine's key must now be
  a file in macenc's `keys/` folder or in `~/.ssh`, and owner-only (mode 600). It used to accept
  any existing file on the PC. Your current machines keep working; a key anywhere else is
  refused with a plain-English reason when the machine is saved.

## 1.48.2 – 2026-12-21
- **`mediaenc doctor` tells the truth about CPU workers and music queues.** A stopped CPU worker
  used to be reported as a “GPU fault” with “reboot or check nvidia-smi”, and the queue was one
  lump count — even when all 2,567 waiting files were music that GPU workers correctly leave alone.
  Doctor now says a CPU worker has no GPU (look at the log, just start it), and reports the queue
  split by kind, warning specifically when music is held up because the CPU worker isn't running.

## 1.48.1 – 2026-12-21
- **Music: 5.1 (and 7.1) FLACs no longer kill the CPU worker.** A multichannel file encoded to
  Opus or MP3 failed with "Invalid channel layout 5.1(side)", and the worker then blamed the GPU
  and stopped after 3 tries — so the whole music queue stalled (2,558 files here). Music encodes
  now downmix multichannel sources to stereo for Opus and MP3 (AAC and FLAC still keep them),
  and music / audio-only / CPU failures are reported as plain failures instead of GPU faults.
  The GPU-fault protection for real video encodes is unchanged. Restart the CPU worker after
  updating; the queued music then encodes.

## 1.48.0 – 2026-12-20
- **API tokens, one per app.** Settings → General → API access now lists your tokens and has a
  "Generate token" button: name it after the app (Home Assistant, Uptime Kuma, Homepage…), pick when it
  expires (never, 30 days, 90 days, a year, or a date), and you get a token shaped `macenc-` + 32 letters
  and digits. It's shown once, hidden as dots with Show and Copy buttons; after that the list shows it as
  `macenc-****…ab12`, because macenc keeps only a fingerprint (SHA-256) of it. Each token shows when it was
  made, when it expires and when it was last used, and has a Delete button. An expired token stops working
  by itself. A token typed in by hand before 1.48.0 keeps working until you delete it.
- How to connect Uptime Kuma, Home Assistant and Homepage is explained on the card, with this PC's address.
- Tokens are never sent to the browser with the other settings any more (the old hand-typed one was hidden
  by its password field only).

## 1.47.0 – 2026-12-20
- **The Music tab works again behind Cloudflare.** Cloudflare's browser cache kept an old copy of the
  Music tab's script for hours, so the page stayed empty and Save folders / Scan now did nothing. Every
  feature file's address now carries the version (music.js?v=1.47.0), so no browser or proxy can run an
  old copy with a newer page.
- **Music library: artists → albums → songs, with pictures.** The Music tab shows the artists (Lidarr's
  artist photo, or a cover), click one for its albums (the cover from the album folder, Lidarr, the songs
  themselves, or MusicBrainz / Cover Art Archive online), and an album for its songs: encoded, queued,
  left as is (hover for why) or not queued yet, with "Encode next". 120 tiles at a time and a search box,
  so 10,000 songs never land on one page. Pictures are made once as small thumbnails in the data folder.
  New setting: Settings → Encoding → Music → Look up missing album covers online (on).
- **Dashboard → Music groups the queue and the waiting songs by artist and album** (click one to see its songs).
- **Scan now runs in the background** and shows how far it is. It used to make the page wait for the whole
  scan (about 13 minutes for 7,800 songs), and the browser or Cloudflare gave up first.
- **The dashboard refreshes far faster with music queued**: no movie-poster lookup for songs
  (3,600 queued songs made each refresh take 7 seconds).

## 1.46.1 – 2026-12-20
- **The Music tab no longer stays empty when its list can't be loaded.** It showed the error in a
  short pop-up only and left the page blank (no format menus, counts or folders). Now it says
  "Loading…", shows the error on the page, and tries again every 5 seconds until it works.
- **Music sits next to TV Shows in the top bar**, as it was meant to (it was added last, after Ask AI).

## 1.46.0 – 2026-12-20
- **CPU worker for music.** Settings → GPUs & machines → This PC has a new tick box, "CPU worker for
  music". It adds a worker with no graphics card that encodes only music, on the processor. While it is
  set up, the GPU workers keep to movies and TV, so music and video encode at the same time. It shows
  on the Dashboard like the others (Start, Stop, start at boot) and runs at a lower priority than the
  GPU workers. Untick it (stop it first) and this PC's GPU workers take music again, as before.
- **The Dashboard is in tabs**: Overview (progress and what each worker is encoding), Movies & TV,
  Music, This PC, Electricity and Activity log, instead of one long page. The tab you last used is
  remembered in this browser. Movies & TV and Music each have their own Up next, Recently finished and
  Waiting lists, and the tab names show how many files are waiting.
- **Fix: a picked file is now really taken off the queue.** pick() deleted the queue row but closed
  the database without saving, so the delete was thrown away. Encoded music files that were gone from
  disk stayed queued for good (218 of them here), and every pick had to read past them again.

## 1.45.1 – 2026-12-20
- **A GPU on another PC no longer gets stuck on music.** Music is encoded on the CPU of the PC that has
  the files, so a worker on another machine turned every music file down — and asked again at once.
  With music in the backlog it did that for hours (one worker used 7 hours of CPU time), never noticed
  a stop request (a restart waited 30 minutes for it), and each queued music file it turned down was
  dropped from the queue until the next scan put it back. Now such a worker is simply never offered
  music: it encodes movies and TV, or waits, and queued music stays in the queue for this PC.

## 1.45.0 – 2026-12-20
- **Settings → Encoding is split by what is encoded: Movies, TV shows, Music and All files.** A bar at
  the top of the page switches between them, so each one shows only its own settings.
  - **Movies:** Video, Audio and Subtitles, as before.
  - **TV shows:** a switch, "Use the Movies settings for TV shows", that starts **on**, so nothing
    changes. Turn it off and TV gets its own Video, Audio and Subtitles settings, starting as a copy of
    the Movies settings. A file counts as TV when it is in one of your TV watch folders.
  - **Music:** the Music settings moved here from Integrations. Lidarr got its own card on
    Settings → Integrations.
  - **All files:** quality check, encoding speed, re-encode detection, before/after pictures, quality
    per title and keep originals.
- **Pick your own audio formats and bitrates for movies and TV.** Settings → Audio → Lossless audio has a
  new **Custom** choice with a format and a bitrate menu each for stereo, 5.1 and 7.1/6.1 tracks:
  EAC3, AC3, AAC, Opus, FLAC (lossless) or "keep as it is". It starts as what Convert does, so picking
  Custom changes nothing until you change a menu. EAC3 and AC3 hold at most 5.1, so a 7.1 track
  becomes 5.1 in them. The extra stereo track has its own format and bitrate menus too (AAC 192k by default).
- The video format is now a menu: AV1 on cards that can encode it (as before), or HEVC everywhere.
- **More music menus:** sample rate (keep / 44.1 kHz / 48 kHz), channels (keep / stereo / mono), FLAC
  compression level 0–12 (8 by default), and two more bitrates, 64k and 224k. The default stays Opus 192k
  with everything kept as it is.
- The encoders that are already running keep working through this update; restart them to use the new
  music options.

## 1.44.0 – 2026-12-20
- **Music: pick the format and the bitrate yourself.** Two menus replace the Small/Balanced/High preset,
  on the Music tab (next to Refresh) and in Settings → Integrations → Music. Change them any time: new
  encodes use the new choice, files already encoded stay as they are.
  - **Format:** Opus (.opus, the default: the best sound for the size), AAC (.m4a, plays almost
    everywhere, Apple devices and cars too), MP3 (.mp3, plays on everything) or FLAC (.flac, lossless;
    it only shrinks uncompressed WAV/AIFF files, and the bitrate menu is switched off for it).
  - **Bitrate:** 96, 128, 160, **192** (the default), 256 or 320 kbps.
  - The default stays **Opus at 192k**. If you had picked Small or High before, macenc keeps that
    choice (128k or 256k Opus).
- Files that are already in the chosen format are left alone (an .m4a that is lossless ALAC is still
  encoded when AAC is chosen), and Opus files are never re-encoded.
- The Music tab's **Save folders** now reads your movie and TV folders from the server before it saves.
  Before, it used the Settings page's copy, which is empty until that page has been opened.
- The Lidarr address no longer comes pre-filled with one home network's address: it starts empty, so any
  install can use it. A Lidarr address you already saved is kept.

## 1.43.1 – 2026-12-20
- **Music now actually queues your music.** The first version of the Music tab compared each file's
  own size to the preset's target and called anything *under* it "already small" — the comparison was
  the wrong way round, so on a library of 7,808 files it left 6,884 alone and queued almost nothing.
  A 44.9 MB FLAC was called "already small" against a 108 MB Balanced target and never touched.
- The decision is now made on **saving**, not on size. macenc reads a track's length and works out
  what it would weigh as Opus at the chosen bitrate; a file is queued only when that is meaningfully
  smaller than what it is now. Files that are already Opus, or that would barely shrink, are left
  alone; everything else is queued. On the 7,808-file test library that queues 4,115 files instead
  of one, and leaves the 2,442 that are already small and the 1,250 with nothing to gain alone.
- The Music scan no longer fights the encoder for the database. The scan writes while it walks the
  folders and `pick()` reads every 30 seconds, so the two could collide and `pick()` died with
  "database is locked" — which stopped the encoder between batches. It now waits up to 60 seconds
  for the scan to finish instead of failing, and the connection is always closed.
- The Music feature's own folder scan is also fixed: it read the wrong threshold constant, so the
  "small" number was used whatever preset was chosen.
- The "high" preset's target is corrected from 180 MB to 144 MB (256k is 256 kilobits, not more).

## 1.43.0 – 2026-12-20
- **Music: a new Music tab turns music files in your music folders into Opus, the same way the
  movies/TV encoder does.** Add music folders (as many as you like) on the Music tab or in Settings →
  Folders; every hour macenc looks for music files big enough to be worth re-encoding and queues them.
  There's no GPU audio encoder, so music runs on a PC's CPU; the GPU workers keep working on movies.
- Three quality presets (Settings → Integrations → Music): **Small** 128k, **Balanced** 192k
  (the default — transparent for most listeners), **High** 256k. All use Opus, the best sound at a
  given size. Files already small enough are left alone.
- **Lidarr is optional** (Settings → Integrations → Music, or the Music tab): paste Lidarr's address
  and API key and macenc asks it questions (read-only) so you can see what it sees.
- POST /api/music/scan queues new music now; POST /api/music/test checks the Lidarr settings;
  GET /api/music reports the tab's numbers.

## 1.42.0 – 2026-12-19
- **The Privacy, Cookies and Terms pages now name the maker: Macforb Studio AI Development (info@macforbe.com).**
  They read the same on every install, so someone who downloads macenc has finished pages with nothing to fill in.
  They say plainly that macenc runs on the owner's own computer and that Macforb Studio AI Development receives
  none of its data; people with a login ask the person who gave it to them about their account and logs.
- Settings → General no longer has the *Privacy & terms* card (who runs this copy, how to reach you, house rules).
  Anything already typed there is simply no longer shown. The footer's © line names Macforb Studio AI Development.
- **macenc is now free, open-source software under the MIT License** (© 2026 Macforb Studio AI Development). The new
  `LICENSE` file ships in every release; the README, the About page, the installer and the Terms say so. The README's
  Install section now says anyone can install it, how to get it with git, and that the installer only sets it up for
  the user who runs it (no root). The About page shows "This copy is run by …" only when a name is set in Settings → General.

## 1.41.1 – 2026-12-19
- **Settings → Notifications → Test works again.** It stopped with `NameError: name 'core' is not defined`:
  when the email code moved into `macenc_core.py` in 1.26.0, one line kept calling `core.load_config()`,
  a name that only exists in the dashboard's code. The test button is the one caller that doesn't hand
  its settings in, so it was the only thing that hit the line; the daily report and the heat alerts
  were sending normally.

## 1.41.0 – 2026-12-17
- **Re-encode detection now trusts a file's own encoder tag.** A studio remux names no encoder, so a file
  that says `x265`, `hevc_nvenc`, `HandBrake`, `macenc` or carries a `crf=`/`cq=` tag is a previous
  encode — and 1.38.0 let its bitrate veto that verdict, which is why real NVENC re-encodes of 4K films
  passed untouched. A named encoder is now enough on its own, checked only against how generous the
  picture data rate is: `NAMED_ENCODER_BPP` (0.100 bits/pixel at 4K, 0.130 at 1080p, 0.150 at 720p,
  0.140 for SD) is deliberately looser than the "unclear" line, so a well-made encode that happens to
  carry a tag still passes. Measured on four real files: three 4K NVENC re-encodes at 0.076–0.085
  bits/pixel are now flagged with confidence; a fourth that names no encoder is correctly left alone.
- Files that name no encoder are judged exactly as before.

## 1.40.2 – 2026-12-17
- **A git clone is now covered by the update safety net too.** 1.40.1 only wrote its record when an
  install was updated from a release tarball, so a clone — which is most installs, including this one —
  had no way back if an update left it unable to start. The record now says how the update was made: a
  clone is put back with `git checkout`, which is exact, and an unzipped copy from the files kept under
  `<data>/.macenc-update/`. If the put-back itself fails, the record is left in place to be retried and
  the log says the install may need attention.

## 1.40.1 – 2026-12-17
- **An update that cannot start now puts itself back.** Before an update restarts the dashboard it writes
  a record to your data folder naming the version it installed and the files it replaced. A version that
  comes up marks that record; once it has come up three times the record is cleared for good. If it never
  comes up, the record is still there on the next start, and macenc puts the replaced files back from
  `<data>/.macenc-update/<version>/` before doing anything else and says so in the log. Nothing of yours
  is touched: only the files the update itself replaced are restored.
- The Updates card says when a version is still being checked this way.
- A damaged or missing record is ignored rather than crashing, and a broken `features/` folder no longer
  stops the dashboard from starting.

## 1.40.0 – 2026-12-17
- **Updates without git**: a macenc unpacked from a release tarball can now check for and install updates
  too. GitHub answers over plain HTTPS — no account, no key, no token — so the Updates card works the same
  whether the install came from a clone or from a downloaded release. A clone whose remote cannot be reached
  falls back to GitHub rather than giving up.
- **Updating an unzipped install** downloads that release's tarball, unpacks it to a temporary folder in
  your data folder, and checks it before anything is replaced: the version inside must be the one asked for,
  and `macenc_core.py`, `web/index.html`, `web/macenc_web.py` and `install.sh` must all be there. Only the
  files a release carries are touched — your `config.json`, the `.tsv` lists, `macenc.db`, logs, keys and
  themes stay exactly where they are. The files it replaces are kept in `<data>/.macenc-update/<version>/`
  so the move can be undone.
- **Where to look for updates** is now a setting (Settings → General → Updates → *Update from this
  repository*), written as `owner/name`. Left empty it uses the clone this install came from, or the official
  repository, so a fork can point itself somewhere else. The Updates card shows which repository it uses.

## 1.39.0 – 2026-12-17
- **Updates**: an **Updates** card on the About page. **Check for updates** asks the repository for its
  newest release and says plainly whether you are on it; **What's new** shows the changelog entries since
  your version; **Update** installs the newest one and the dashboard restarts itself; **Go back to…**
  lists the last 20 releases so you can move to an older one (going back asks you to press it twice,
  and only the program folder changes — your data, settings, lists and files stay put).
  **Restart macenc** restarts without changing anything.
- **Automatic updating is a switch, off by default** (Settings → General → Updates). With it on, a check
  that finds a newer version installs it *only when no GPU is encoding*, so a restart never interrupts a
  file mid-encode; otherwise a new version simply waits for you on the About page. Checks run every six
  hours in the background and never hold the database open while git works.
- Feature plug-in `features/self_update.py` with its page code in `web/features/self_update.js`, plus one
  mount point in `index.html`. It uses the git checkout macenc is installed from: if the folder is not a
  checkout (an unzipped tarball) the card says so instead of failing, and if you have edited macenc's own
  files an update is refused rather than overwriting them.

## 1.38.0 – 2026-12-17
- **Re-encode detection** (Settings → Encoding → **Re-encode detection**): files that look like they
  were already encoded — a previous macenc encode or a low-quality remux — are reported instead of
  being encoded a second time. check.py's "already small" rule compares a file's TOTAL bitrate with a
  target and misses those; this measures the file's **bits per pixel** (its own width, height and frame
  rate), which gives them away: a 1080p encode lands near 0.03–0.06 bits/pixel where a good remux is
  0.08 or more. It also reads the encoder name a file carries in its own metadata (x265, x264,
  HandBrake, macenc, a crf=/cq tag — a studio remux names none) and its bytes per second of runtime,
  which only ever backs up the other two. Thresholds per resolution, with a deliberate grey zone:
  4K 0.030/0.055, 1080p 0.045/0.080, 720p 0.060/0.100, SD 0.050/0.090 bits/pixel — below the first
  line is "already encoded", between the lines is "may already be encoded", above is left alone.
- What happens is a choice (default: **warn only**, the reason is written to encode.log and shown on
  the title's page while the file is still encoded). "Skip" drops a file only when two signals agree;
  everything in the grey zone is reported, never skipped. Files macenc can't measure (no duration, no
  frame rate, a probe that failed) are left to the normal rules.
- Feature plug-in `features/reencode_check.py`, using the existing "exclude" hook — no other file changed.

## 1.37.1 – 2026-12-17
- **The full rescan no longer freezes the backlog.** A file was only checked again when its size and
  time differed from the last record *and* it wasn't already marked as a backlog candidate — so once a
  file had been encoded (smaller now, but still marked "backlog") it was never looked at again and its
  line stayed in `candidates.tsv` for ever. The daily rescans reported "0 checked" while 1,362 encoded
  files sat in the backlog list. Now a file is left alone only when its size *and* time still match,
  and a backlog line is dropped as soon as the file is one macenc has already encoded (the rescan
  reports how many: "N dropped from the backlog (M of them already encoded)", also on the Settings page).
  Nothing is encoded differently and no file is deleted: this only tidies the list. On this install the
  next full rescan clears 1,463 stale lines and leaves the 2 files genuinely still to do.

## 1.37.0 – 2026-12-17
- **Themes**: a new setting, Settings → General → **Themes**, changes the look of the whole app on
  every page and every device. Ten themes ship with it: Apple TV (the current look, still the
  default), Light (a real light mode), macOS Sonoma, Windows 11, Linux (GNOME), Android 14, Roku,
  webOS, Vaporwave and Matrix, plus "Follow the system" (light or dark from your operating system).
  Each theme is one block of CSS custom properties in `web/features/themes.css` — adding a theme
  later is one CSS block and one line, no other changes.
- **Create and upload your own themes**: the Themes card has a builder — type the colours and shapes
  (only what you fill in changes), preview them on the page, then save. Or upload a small JSON theme
  file (id, name, values, optional simple CSS rules); it is checked (known settings only, safe
  characters, size limit) and kept in the data folder (`DATA/themes/`, so move-data and backups
  include it). Your themes appear in the picker as "<name> (my theme)" and can be selected like the
  built-in ones. New routes: `/api/themes`, `/api/theme`, `/api/themes/save`, `/api/themes/delete`.
- The choice is saved in config.json (so every device gets the same look) and also remembered in the
  browser (`macenc.theme`, listed on the cookies page) so the login page matches before you log in.
- Feature plug-in `features/themes.py`; the settings save code re-checks a feature's list of choices
  against the live feature, so choices that can change after start-up (like uploaded themes) validate.

## 1.36.1 – 2026-12-17
- **Privacy, cookies & terms page rewritten** in a general, operator-neutral voice suitable for a
  public-facing app: no personal wording, and the warranty/liability lines now protect the software's
  authors as well as the operator ("as is", open-source). The top tabs now work as real tabs: only the
  section you click is shown (/privacy, /cookies, /terms), instead of one long page with jump links.

## 1.36.0 – 2026-12-17
- **Documentation folder** `docs/`: a developer's map of the codebase written from the code at
  1.35.0 — `README.md` (index), `architecture.md` (how the parts fit together), `code-map.md`
  (every file and its job) and `development.md` (testing, releasing, the rules that bite).
  No behaviour change; the shared AI notes (`macforbe/ai-agent-notes`, folder `macenc/`) remain
  the source of truth for the must-follow rules and operations.

## 1.35.0 – 2026-12-15
- **Cookie notice** (EU cookie law) on the first visit, the login page too: macenc has one cookie, needed to stay logged in. Display choices (last Settings page, notifications seen, …) are only saved in the browser after **Accept all**; with **Essential only** they're forgotten when the page closes. **Choose** shows the two kinds. "Cookie settings" in the footer asks again.
- **Privacy, cookies & terms page** at /privacy, /cookies and /terms (public, linked from the login page and the footer). It says plainly what this app stores (account, login cookie, security logs, what you type into Ask AI) and which services it talks to, lists every cookie and browser-storage key, and gives short terms of use. Fill in who runs it and a contact in **Settings → General → Privacy & terms**.
- **Footer** on every page: version, About, Requirements, Privacy, Cookies, Terms, Cookie settings, © year and name.
- **Nicer header**: a live status chip ("2 GPUs encoding · 640 waiting", green pulse, orange when a machine is offline; click for the dashboard), the app menu again as **plain icons on the right** (Settings, Requirements, Setup, About, Log out; the open page's icon is lit), and a thin blue-to-purple line under the bar. On phones it stays on one row (Settings and Log out as icons; the rest in the app menu).

## 1.34.0 – 2026-12-15
- **Thumbnails without Radarr/Sonarr** (Settings → Library). Files that Radarr and Sonarr don't know about, or every file if you don't use them, now get a poster too (Plex isn't needed). macenc uses the first that works: artwork next to the file (`<name>-poster.jpg`, `poster.jpg`, `folder.jpg`, `cover.jpg`… in its folder or up to 2 above it), cover art inside the file (MKV attachment, MP4 cover), **TMDB** if you paste a free TMDB key (title and year are guessed from the folder name; the poster plus title, year, overview and rating are saved), or a picture from the video about 10 % in (made on the processor at low priority, never the GPU; HDR is tone-mapped). All episodes of a show share one poster, each title is looked up on TMDB only once, and "nothing found" is tried again after a day.
- **macenc asks where to keep them.** Until you choose a folder, nothing is saved: the dashboard asks once ("Use this folder", "Use the default (data folder)" or "Not now"), and Settings → Library and the Requirements page have it too. The default is `thumbnails` in the data folder, which move-data includes.
- Plug-in system: new hook `file_poster(path, cfg)`; `/api/poster?local=…` is answered by the feature.

## 1.33.0 – 2026-12-14
- **Clear On/Off switches.** Keep originals (Settings → Encoding), Before/after pictures (Settings → Encoding) and Quiet hours (Settings → GPUs & machines) now have a big On/Off switch at the top of their card that saves the moment you flip it, with a line saying what that state does (e.g. "Off: the original is deleted as soon as its encode is checked"). The card's other settings are dimmed while it's off. Keep originals is still off unless you turn it on.
- Plug-in system: a "bool" field with "switch": True (and "on"/"off" texts) is drawn as such a switch.

## 1.32.0 – 2026-12-14
Six new features, each a plug-in in features/ (switch any of them off by renaming its file to start with "_"):
- **Keep originals (safety net), off by default** (Settings → Encoding → Keep originals). Instead of deleting an original after its encode, macenc moves it into a hidden `.macenc-originals` folder at the top of its watch folder, on the same drive (no extra drive needed, the move is instant). Kept for 14 days (you choose), and the oldest go first when a drive gets below the "keep free" amount or the per-drive limit. If there isn't room for both, the original is deleted as before. On the movie's or show's page: **Restore original** (the encode is deleted and macenc won't encode it again by itself) or **Encode again from original** (e.g. after choosing Best quality). Plex is kept out of that folder with a `.plexignore`.
- **Before/after pictures** (on by default): just before an original is replaced, three moments (20/50/80 %) of the original and the encode are saved as pictures with the processor at low priority; HDR is tone-mapped so it looks right in a browser. Compare them with a slider on the movie's page, or with "Before / after" on an episode. The last 400 encodes are kept (about 1 MB each).
- **Quiet hours** (Settings → GPUs & machines): pause chosen GPUs during set hours (every day, weekdays or weekends; across midnight works). The encode is frozen in place and continues when the quiet hours end.
- **Search from anywhere**: Ctrl+K (⌘K) or "/" opens a search for movies, shows, pages, Settings sections and actions (pause/resume/stop a GPU, quick scan, log out). Also the ⌕ button in the top bar.
- **Notifications**: a bell in the top bar lists what happened (finished encodes, failures, GPU errors, heat, machines offline, low quality scores, and "GPUs idle while files are waiting" after 10 minutes). Optional browser pop-ups while the dashboard is open, and a webhook for Discord, ntfy (phone push) or Home Assistant/any JSON address (Settings → Notifications). The dashboard can now be **installed as an app** (manifest: Chrome/Edge "Install", iPhone "Add to Home Screen").
- **Stats page**: space saved per library folder, per GPU (time per file, files per hour) and per day for the last 30 days, a forecast, the biggest savings, and a **CSV download** of every encode.
- **API access**: a read-only token (Settings → General) for /api/v1/status, /api/v1/stats and /api/v1/events, sent as "Authorization: Bearer <token>", for Home Assistant, Homepage or scripts.
- Plug-in system: new hooks keep_original, before_replace, hold_worker; a route may return features.Raw(bytes, type) for pictures and files; the dashboard offers the "status" and "backlog" services.
- encode.sh asks the safety net before deleting an original and calls before_replace; a GPU uses this after it restarts.

## 1.31.0 – 2026-12-14
- **App menu under the icon.** Click the macenc icon (top left) for Settings, Requirements, Setup, About and Log out. The tab bar keeps the everyday pages (Dashboard, New, Movies, TV Shows, Ask AI), so it fits on one line down to 860 px. The menu closes on a choice, a click elsewhere or Esc, and works with the arrow keys; the icon stays highlighted while one of its pages is open.

## 1.30.1 – 2026-12-14
- Fixed: **both GPUs stopped with "Backlog done" while 681 files were waiting.** A claim file in state/claims was empty (its worker stopped between creating it and writing the file name into it, 2026-12-13 17:34). It blocked the first backlog file, and because a lost claim ends the search for that round, the GPUs never got past it. Empty claims older than 2 minutes are now cleared (and logged) when a GPU looks for its next file.

## 1.30.0 – 2026-12-14
- Fixed: **Plex analysis no longer slows the PC down all day.** After each encode macenc asks Plex to analyse the new file (intro/credits markers); Plex also measures audio loudness then, on every core. With 10–15 encodes an hour that kept the processor busy (load ~20 on 16 threads on 2026-12-14). Now macenc sends these requests one at a time, only when Plex isn't already analysing something (its /activities list), and by default only between 2 and 7 in the morning (new feature `plex_schedule`, Settings → Integrations → Plex analysis schedule: those hours, or right after each encode). Files encoded during the day wait until then.
- On this PC: Plex's hidden setting `LoudnessAnalysisThreads` set from 0 (every core) to 2.
- Plug-in system: hook `plex_analyze_wait`.

## 1.29.0 – 2026-12-14
- New: **quality per title** (feature `title_quality`). On a movie's or show's details page, "Quality for this title": Best quality (CQ 24/25 and higher caps, no animation step), Normal, Smaller files, or Never encode (dropped from the waiting list and the queue, with a log line). Only files that aren't encoded yet change; originals aren't kept, so an encoded file needs a fresh download for better quality. Choices live in `title-quality.json` in the data folder (backed up, moved by move-data).
- New: **blockbusters get Best quality by themselves** (Settings → Encoding → Quality per title, off by default). Uses the Popularity rule (IMDb votes ≥ 250,000, or new and popular; minimum rating). The details page says why ("Blockbuster (1,034,694 IMDb votes)"); a choice on the page always wins, including Normal.
- New: **encoding speed** (feature `speed`, Settings → Encoding): Faster (NVENC p3), Balanced (p5, as before) or Slowest (p7, full-res multipass). On these cards p7 made the same size files as p5 at half the speed, so Slowest is only for a little extra detail. Applies from each GPU's next start.
- The encode log shows the choice: `ENCODE [4K hdr=1 cq=24 title-best] …`, and the speed when it isn't p5.
- Plug-in system: hooks `encode_quality` and `exclude`.

## 1.28.0 – 2026-12-13
- New: **details page** (feature `details`). Click a poster or title anywhere (Encoding now, Up next, Recently finished, the waiting list, the New, Movies and TV Shows tabs) to open the title's own page, Apple TV style: its fan art across the top, poster, title, year, runtime, rating, genres, IMDb/TMDb/Rotten Tomatoes/Metacritic scores, the story, and buttons: Encode next, Trailer, Rescan in Plex, and links to Radarr/Sonarr, IMDb, TMDb/TVDB.
  - Movies: macenc's state (encoded and saved, waiting, skipped and why, quality check), the file (video, HDR, audio, subtitles, size, quality, path) and Radarr's info (studio, collection, added, monitored).
  - Shows: every season and episode with its file and macenc state, "Encode next" for waiting episodes, "Encode waiting episodes", and the episode you clicked highlighted.
  - macenc history: the encode log lines for the title (which GPU, when, sizes, quality check, failures, stops).
  - The address changes to `#details?…`, so the browser's Back button, bookmarks and reloads work.
  - Settings → Library → Details page: optional Radarr/Sonarr addresses for the links, if the ones in Integrations only work on this PC.
- Plug-in system: a feature tab can be `{"hidden": True}` (a page with no tab button).

## 1.27.0 – 2026-12-13
- New look, "think Apple TV": near-black background with a soft glow, frosted-glass cards, capsule buttons (the main one white, like a focused Apple TV button), a tab bar in a frosted capsule with the open tab in white, big bold section titles, thin white progress bars, status pills with a live dot. Applies to every tab.
- Dashboard → Encoding now: each GPU gets a big banner with the title's fan art from Radarr/Sonarr behind it (slowly moving), the poster, a clean title ("Solo Leveling", "S02E05 · …"), resolution and codec badges, progress and the buttons. A GPU that isn't encoding shows its state (Offline, All caught up, Stopped).
- Dashboard → Files: the queue ("Up next") and "Recently finished" are now poster shelves you scroll sideways; queue posters show their place, finished ones the space saved (−79%). To top / Remove appear when you point at a poster (always on phones). Titles without a poster get a dark tile with the name.
- The page only redraws what changed on its 3-second refresh, so posters don't blink.
- `/api/poster?…&art=fanart` gives the wide fan art (1280 px JPEG, cached in cache/posters); "Recently finished" items carry their poster.

## 1.26.0 – 2026-12-13
- New: **`mediaenc doctor`** checks everything in a few seconds and prints ✓ / ! / ✗ with a fix for each problem: the dashboard and GPU worker services (and a worker stuck with no progress for 15 minutes), the GPUs (on this PC and over SSH) and their temperatures, free space in the temp, data and watch folders, the last hourly scan and whether the queue moves, Radarr/Sonarr/Plex (if set up), errors in encode.log in the last 24 hours, broken feature files and missing software. `--json` for scripts; exit code 0/1/2 = ok/warn/fail.
- New: **`/api/health`** (feature `health`) for Uptime Kuma, Home Assistant or a Docker health check, built on the same checks. Without a login it only answers `{"status": "ok|warn|fail", "version"}` (HTTP 503 on fail), since the dashboard may be public; logged in, or with the health token from Settings → General (`?token=…` or header `X-Macenc-Health-Token`), it lists every check and its fix. Checked at most once a minute.
- New: **heat alerts** (feature `alerts`, Settings → Notifications). When the heat guard pauses a GPU for heat, macenc writes an ALERT line in encode.log and sends an email (with the daily-mail settings) and/or a webhook message (ntfy or Discord); at most once per GPU per hour, plus an "all clear" when it's encoding again.
- New: **separate data folder.** Settings and data (config.json, macenc.db, the .tsv lists, encode.log, logs/, cache/, state/, queue/, tmp/, keys/, web/auth.json, backups/) can live outside the program folder: `MACENC_DATA`, else the folder in `<program>/data-folder`, else the program folder if it already has config.json (every install before this one, including this PC: nothing moves), else `~/.local/share/macenc` for new installs (`./install.sh --data DIR` picks another). Every part asks `macenc_core.py data-dir`. **`mediaenc move-data <folder>`** moves it: refuses while a GPU worker runs, stops the dashboard for the move, copies, checks every file (and the database), points the temp/backup/SSH-key settings at the new folder, switches, and leaves the old copy for you to delete.
- Fixed: **a GPU fault no longer marks files as failed.** When ffmpeg fails, a 3-frame test encode now checks the GPU itself; if the GPU can't encode (like the 2080 Ti's "cuInit failed: CUDA_ERROR_UNKNOWN" at 17:33 today, which marked 54 files "ffmpeg failed" in one minute), the file goes back in the queue, the worker waits 5 minutes, and after 3 faults in a row it stops with a "GPU fault" note (shown by `mediaenc doctor`). The 54 files were un-marked and are back in the backlog.
- Plug-in system: features can now have routes anyone may call (`public_get`), and there's a `heat` hook. Mail sending moved to `macenc_core.send_mail` so features can use it.

## 1.25.0 – 2026-12-13
- New: **features are plug-ins now.** A feature is one file in `features/` (plus its page files in `web/features/` if it has a tab), and macenc connects it by itself when the dashboard starts: its settings section and defaults, a Settings card drawn from its fields (saved and checked by type: on/off, text, address, secret, number, choice, folder; secrets never go back to the browser), its web routes, its dashboard tab, background jobs, and hooks into macenc (after each encode, the Requirements page, its on/off switch). How to write one, with a template: `features/README.md`. A broken feature file is left out instead of stopping macenc.
- Changed: the **New tab** and **Bazarr** are the first two features (`features/new.py`, `features/bazarr.py`); they work as before. Their old code in `macenc_new.py`, `macenc_requirements.py`, `arr_extras.py` and the dashboard is gone. New setting: Settings → Library → New tab → how many days it looks back by default.
- The other parts (Plex, Radarr/Sonarr, popularity, AI, email, power…) still use the old wiring and move over to features one release at a time.

## 1.24.0 – 2026-12-13
- New: **New tab**, with *Movies* (from Radarr) and *TV Shows* (from Sonarr). It lists what they downloaded in the last 3, 7, 14 or 30 days and where each file stands: downloading in qBittorrent (with how far along, and "stalled" when nobody is sending it), being copied in, waiting to encode, encoding now, encoded (before → after), skipped (with the reason in plain English), not queued yet, or gone (replaced by a better copy). Each shows when it was added and, for files still to do, about when a GPU will start it and how long it should take. The estimates come from how fast each GPU did similar files before (measured from encode.log, per GPU and resolution, upload/download to another PC included) and from what's ahead of it in the queue. It refreshes every 30 seconds while open. Read only: it only asks Radarr/Sonarr for their queue and history. Without Radarr/Sonarr the tab just says there's nothing.
- New: **small posters** in the New tab, in the Dashboard's *Encoding now* cards and in the *Queue* list (the same cached thumbnails as the Movies/TV Shows pages, so Settings → Library → "Show poster thumbnails" switches them all). Files that aren't in Radarr/Sonarr just show no picture.

## 1.23.0 – 2026-12-12
- New: **Setup wizard** (new *Setup* tab). It opens by itself after the first login on a new install and goes through: a check of this PC, your folders, the GPUs to use, the apps you already have (Radarr, Sonarr, Bazarr, Sign in with Plex), the apps you might install, the AI helper, and a finish page that builds the list of files to shrink and starts the GPUs. Only folders and a GPU are needed; every app is optional. "Finish later" closes it; the Setup tab opens it again. On this PC it's marked done, so it doesn't pop up.
- New: **install guides with a ready-made Docker file**. On the wizard's *Install apps* page (also from Requirements → "Setup wizard & install guides"), each app has what it does, why it helps with macenc, its own "After it starts" steps and a link to its guide: Radarr, Sonarr, Prowlarr, qBittorrent, Bazarr, Plex, FlareSolverr. Tick the ones you want and macenc writes a `docker-compose.yml` with your movie, TV and download folders at the same paths inside the containers (no path mapping), macenc's queue hook already mounted, and your user and time zone. Copy it, or save it into a folder you pick (never over an existing file). How to install Docker itself is shown for Ubuntu/Debian, Fedora and Arch.
- New: **Browse…** next to every folder box (watch folders, temp, backup, Radarr/Sonarr config folder, and the wizard's folders). It lists the folders on this PC (never files), has shortcuts to your home folder and every mounted drive, and can make a new folder.
- New: **paid AI services** in Settings → AI helper (and the wizard): OpenAI, **Anthropic (Claude)**, **DeepSeek**, Google Gemini, Mistral, xAI (Grok), OpenRouter and Groq, besides the free local ones. Each shows where to get an API key and that you pay per use. Claude is called through its own API (no extra Python packages), with low effort for quick, cheap answers, and Claude's automatic fallback to another Claude model if a safety check declines a question. Addresses that already end in a version (like Google's) now work; a clear message appears when a service refuses the key or the account is out of credit.
- Fixed: the backup folder couldn't be saved while it was the new default (`backups` inside macenc); that one folder is now allowed. The dashboard's CPU temperature no longer says "Ryzen" on every PC.

## 1.22.1 – 2026-12-12
- Fixed for new installs: the nightly backup's default folder was this author's PC's backup drive (`/mnt/nc-backup/macenc`). It is now a `backups` folder inside the macenc folder; pick another drive in Settings → General → Backup. Installs that already saved a folder keep it.
- Fixed: the AI helper's notes described this author's PC (its GPUs, its backup folder, "SSIM here"); they are now general.

## 1.22.0 – 2026-12-11
- New: **Dashboard port** (Settings → General). Type a new port (1024–65535) and press "Change port": macenc checks nothing else uses it, saves it, restarts only the dashboard on it (encodes keep running) and moves the open page to the new address. If you reach macenc through a reverse proxy or tunnel, change the port there as well (on this PC: Caddy's `encode.macforbe.com` points at port 8095).

## 1.21.0 – 2026-12-11
- New: **Bazarr on the Requirements tab.** macenc checks whether Bazarr answers at its address and accepts the API key, and shows an On/Off switch for "re-check subtitles after each encode" (the same setting as Settings → Integrations → Bazarr). The switch can only be turned on once Bazarr is connected. When Bazarr isn't installed, the page explains why it's recommended and shows the easiest way to install it (one Docker command, then login, Radarr/Sonarr, languages and providers in Bazarr).
- Changed: on phones the Requirements tab shows what was found under each item instead of in a narrow column beside it.
- This PC: a ready-made Bazarr stack is in `/mnt/nvme_data/docker/stacks/bazarr` (see its README.md). Its settings are pre-filled with Radarr, Sonarr and an API key that macenc already has. Caddy sends `bazarr.macforbe.com` to it. Starting it, setting its login and adding the hostname in Cloudflare are left to you.

## 1.20.0 – 2026-12-11
Twelve new features, each with its own setting:
- New: **GPU temperature guard** (Settings → GPUs & machines → GPU temperature). Two sliders: "pause at" (default 85 °C) and "continue once it has cooled to" (default 75 °C). Every 15 seconds the web service checks each GPU that is encoding; a GPU that is too hot has its encode frozen in place (nothing is lost) and continued by itself once it's cool. The worker card says why it's paused. macenc only continues encodes it paused itself, never one you paused. Made for this PC's 2080 Ti, whose fan is dead.
- New: **give way to Plex** (Settings → Plex). While Plex is transcoding a stream on a GPU of this PC, the encode on that same GPU is paused, and continued when the stream ends. Encodes on other GPUs keep going.
- New: **audio-only shrinking** (Settings → Encoding). Files with HEVC video that's already about the size macenc would make were skipped, even when they carry huge lossless audio (TrueHD, DTS-HD MA). Now their video is copied untouched and only the audio is converted, with the Audio settings (EAC3 5.1 640k / AAC 7.1 768k), if that saves at least 5% (a setting). It runs on this PC without a GPU, in a few minutes per film, after the video backlog. New downloads are checked straight away; files already judged "small" are checked by the daily full rescan or with "Look for these files now" (the first run probes about 4,700 files, roughly 10 minutes). No safety copy of the original is kept, as with every encode.
- New: **Radarr/Sonarr tag** (Settings → Radarr / Sonarr). After an encode the movie or show gets the tag `macenc-encoded` (the name is a setting), so you can filter by it in Radarr and Sonarr. "Tag everything already encoded" tags the ones done before. Only a tag is added.
- New: **wait for whole seasons**. While Sonarr's queue still has more of the same show and season downloading or importing, its episodes stay in the queue and are encoded together once they're all in (at most 24 hours, a setting).
- New: **x265 download check**. "Check: do downloads prefer x265?" shows how each quality profile in use scores x265 releases. It changes nothing: here Recyclarr already gives "x265 (HD)" +100 in the 1080p profiles (HD Bluray + WEB, WEB-1080p), and Recyclarr would overwrite any change macenc made.
- New: **Bazarr** (Settings → Integrations → Bazarr). After a file is replaced, Bazarr is asked to rescan that movie or show and re-sync its subtitles to the new file. Off until Bazarr is installed and its address and key are filled in.
- New: **Plex intro/credit markers** (Settings → Plex). About 2 minutes after the rescan, macenc finds the new file in Plex and asks Plex to analyse it, so Plex looks for intro and credit markers again (if Plex's own marker setting includes "when media is added"). It retries for up to 30 minutes if Plex hasn't noticed the file yet.
- New: **stronger compression for animation** (Settings → Encoding, on by default). Animated films and shows (an Anime/Animation folder, or the genre Animation / type anime in Radarr/Sonarr: 328 films here) get a quality number 2 higher (CQ 28 → 30) and a 20% lower bitrate cap. The encode log shows "animation".
- New: **quality check** (Settings → Encoding → Quality check, on). Before the original is replaced, a 30-second sample from the middle of the new file is compared with the original: VMAF if ffmpeg has it, otherwise SSIM (this PC's ffmpeg has no VMAF). A score below the minimum (SSIM 0.96 / VMAF 90) is flagged on the Dashboard (new "Quality checks" card), or, if you choose, the original is kept. About 25 seconds of CPU per 4K encode.
- New: **estimated finish date** (Dashboard → Progress): when the backlog will be done at the pace of the last 7 days, all GPUs together.
- New: **savings chart** (Dashboard → Progress): space saved per week for the last 12 weeks, movies and TV stacked, plus the electricity cost per TB saved.
- New: **nightly backup** (Settings → General → Backup, on). Every night at 03:30 the settings, login, SSH key, database and file lists are saved to `/mnt/nc-backup/macenc/macenc-backup-<date>.tar.gz` (about 1 MB, owner-only because it holds secrets); the newest 14 are kept. "Back up now" makes one straight away.
- Fixed: the top bar pushed "Log out" off the screen in windows between 760 and about 1,100 pixels wide; it now wraps onto two lines there too. On phones, a long folder name in a "Free on …" tile made the page wider than the screen.
- New files: arr_extras.py, audio_shrink.py, quality_check.py, macenc_guard.py, macenc_stats.py, macenc_backup.py, after_encode.py. encode.sh changes take effect when each worker next starts; an older encode.sh still running is never offered audio-only jobs.

## 1.19.0 – 2026-12-11
- New: AV1 on graphics cards that can encode it. Each worker tests its card when it starts (a 0.2-second test encode, saved in state/<worker>/av1); a card that can encode AV1 (NVIDIA RTX 40-series and newer) then encodes to AV1, which is about 20–30% smaller than HEVC at the same picture quality. Cards that can't keep using HEVC. AV1 uses the same quality settings converted to its scale (quality number × 63/51, so 28 becomes 35) with a bitrate cap 25% lower. Settings → Encoding → "Use AV1 on graphics cards that can encode it" is on by default; turn it off to use HEVC everywhere, for TVs and Plex players that can't play AV1. Each worker card on the Dashboard shows an HEVC or AV1 badge, and Settings → Encoding lists what each card can do.
- On this install neither encoding card can do AV1 (the RTX 2080 Ti and RTX 3090 Ti both answer "Codec not supported"), so nothing changes here: they keep encoding HEVC. The AV1 encode itself is untested for that reason.

## 1.18.0 – 2026-12-11
- New: backlog order "Fullest drive first" (Settings → Queue behaviour). The workers take files from the drive with the least free space (as a share of the drive), biggest files first, so space comes back where it is running out. Free space is measured every time a worker picks a file, so once enough is freed that another drive is fuller, they move on to that drive by themselves. Switched on here: /mnt/tv was 97% full (139 GB free) with 1,199 episodes (2.06 TB) waiting.

## 1.17.2 – 2026-12-11
- Fixed: the full rescan now runs by itself once a day (the hourly scan starts it when the last one is more than 23 hours old; it takes a few seconds). Until now it only ran from the Settings button, and it had never run on this install, so files deleted or renamed outside macenc stayed in the backlog for good. The first run removed 7 of them. Turn it off with `scan.daily_rescan` in config.json.
- Fixed: a new download that isn't worth encoding (already small, Dolby Vision, ...) was checked twice: once when Radarr/Sonarr imported it, and again at the next hourly scan, because its file was newer than the last scan. macenc now remembers the check (with the file's size and time), so the scan leaves it alone until Radarr/Sonarr replace it.
- Fixed: after macenc turned "Film.MKV" (or .mp4) into "Film.mkv", the full rescan called the old name "replaced by another file" and asked Radarr and Plex to rescan for nothing.
- Checked: all API endpoints answer, scripts pass `bash -n`, and the three films that the old length check failed (Silent Hill: Revelation, Dune, Super Troopers 2) have now encoded fine.

## 1.17.1 – 2026-12-11
- Fixed: the dashboard fits a phone screen. Before, every page was more than twice as wide as a phone (about 860 pixels on a 375-pixel screen), so you had to scroll sideways. On narrow screens the top bar now uses two lines: the name and Log out on the first, and the tabs on the second, which scroll sideways inside the bar. Number tiles sit two per row. Movie and TV cards use a smaller poster. Long tables scroll inside their own card instead of widening the page. Checked on every tab at phone width; the layout on a computer is unchanged.

## 1.17.0 – 2026-12-11
- New: macenc has an app icon and a logo: a film frame with a play button squeezed by two arrows (the same video, made smaller), in the dashboard's blue-to-green colours. They are in `web/brand/`: `icon.svg` (the app icon), `favicon.svg` (a simpler version for the browser tab, still clear at 16 pixels), `icon-180.png` and `icon-512.png` (phones' home screens and older browsers), `logo.svg` (icon + name, for dark backgrounds) and `logo-on-light.svg` (for white backgrounds). Use these from now on.
- New: the browser tab shows the icon and reads "macenc – GPU re-encoder". The top bar shows the icon next to the name, and the login page and the About page show the logo.
- Changed: the dashboard is grouped into sections, each with a title and a one-line description: Progress, Encoding now (the workers with their graphics cards), Files (queue, recently finished, waiting to encode), This PC, Electricity and Activity log.
- Fixed: on a narrow screen, two-column cards no longer ask for more width than the screen has.

## 1.16.0 – 2026-12-11
- New: Settings → Integrations → "Popularity: 4K or 1080p". Every 5 minutes macenc gives each new movie in Radarr (monitored, nothing downloaded yet, not downloading) the 4K profile if it is a blockbuster and the 1080p profile if not, then starts the search. A blockbuster has at least 250,000 IMDb votes, or is new (in cinemas less than 365 days ago, or not out yet) with a TMDb popularity of at least 60. A movie rated below 6.0 on IMDb (or below a Rotten Tomatoes % you choose) never gets 4K. All the numbers are settings. It uses the ratings Radarr/Sonarr already have, so no extra API keys are needed. Each decision is saved as a Radarr tag (macenc-4k / macenc-1080p) and written to the encode log, so a profile you change by hand is never changed back. Shows in Sonarr can be done the same way, by votes and rating (off by default). `arr_popularity.py --dry-run` shows what it would decide.
- Changed here: the four Trakt import lists in Radarr no longer search the moment a movie is added (they wait for this check) and default to the 1080p profile.

## 1.15.0 – 2026-12-11
- New: theater recordings are never encoded. A file is skipped as a "theater recording" when its name or folder says CAM, HDCAM, TS, HDTS, telesync, TC, telecine, PDVD or workprint after the year (so a film called "Cam (2018)" is still encoded), or when Radarr recorded its quality as CAM, Telesync, Telecine or Workprint, or its release name says so. Radarr renames files, which hides those words, so check.py asks Radarr (its file list is kept in cache/radarr-files.json for 10 minutes). When the proper copy replaces it, that one is encoded as usual.
- New: Settings → Radarr / Sonarr → "Stop Radarr upgrades after a good-enough encode". After each hourly scan, a monitored movie that macenc has finished with (encoded, or already about Balanced size) is unmonitored in Radarr when it is 1080p with 7.1 audio, 4K HDR with 7.1 audio, or its digital/disc release was more than 90 days ago (the number of days is a setting). This saves downloading and encoding again for a picture that looks the same after encoding. Each change is written to the encode log; click the movie's bookmark in Radarr to undo. Only "monitored" is changed, nothing is deleted. `arr_upgrades.py --dry-run` shows what it would do.
- Fixed: the command-line scans could not load macenc's own helper files (Python's -I option leaves the folder off the import path), so a full rescan from the command line never asked Radarr/Sonarr to rescan deleted files.

## 1.14.3 – 2026-12-11
- Fixed: good encodes were thrown away as "duration mismatch" when the original had a subtitle track running a few seconds past the end of the film (common on Blu-ray rips). The check now compares the length of the video track itself, still allowing at most 2 seconds' difference. Silent Hill: Revelation, Dune and Super Troopers 2 failed this way and are back in the backlog; Insidious: The Red Door and Thor: Love and Thunder stay skipped, as their encodes really were 2.4 s and 9.8 s short.
- New: `macenc_core.py video-length FILE`.
- Fixed: `mediaenc` acted only on the last worker named (`mediaenc stop --after local ccs` stopped only ccs). start, stop, pause, resume and autostart now take several names.
- Safety: `mediaenc` refuses an unknown worker name instead of acting on every GPU.

## 1.14.2 – 2026-12-11
- Fixed: the Power page stopped loading in 1.14.1 (it read the database after closing it).
- Fixed: the dashboard kept showing the last file's progress after a GPU had finished and was waiting for new files.
- Fixed: auth.json (password hash, 2FA secret) is now created private (600) from the start, like config.json.
- Safety: deleting a movie or show is refused if Radarr/Sonarr says it lives directly in a watch folder (that would delete the whole folder).
- Fixed: a watch folder reached through a symlink is now checked after following the link; duplicates are no longer added twice.
- Fixed: "Test" on an unknown machine gives a plain message instead of an error; one failed Radarr/Sonarr rescan no longer stops the rest.
- Readability: short variable names (d, s, m, q, w, st…) renamed to plain words in every Python file, checked automatically so the program does exactly the same thing; a list of common names is at the top of macenc_core.py.
- Tidy-up: unused imports removed; arr_import.py marked as a one-time script.

## 1.14.1 – 2026-12-11
- Fixed: a Radarr/Sonarr import could be lost if the queue was read while the hook was still writing it (".tmp" files are now left alone until finished).
- Fixed: the web page and an encoder reading the queue folder at the same moment could crash or add a file twice; each queue file is now claimed before it is read.
- Fixed: database connections were never closed; they now close after each use.
- Fixed: config.json is now created private (600) from the start, and two saves at once can no longer collide.

## 1.14.0 — 2026-12-10
- Files deleted outside macenc: each full rescan removes them from the queue and scan records, asks
  Radarr/Sonarr and Plex to rescan, logs them and lists them on the dashboard ("Library changes").
  Safety: a missing or empty watch folder (unmounted drive?) is never cleaned, and if more than 20 files
  vanish at once nothing is cleaned and the dashboard warns (scan.cleanup_limit).
- Security:
  - Access log (logs/access.log, nginx format) and login log (logs/auth.log) for CrowdSec and fail2ban.
  - Captcha (built in, no outside service) after 2 failed logins from an address, or for everyone
    during a wave of failures.
  - Two-factor login with any authenticator app (QR code or setup key) and 10 one-time recovery codes.
  - CrowdSec bouncer: macenc refuses visitors CrowdSec has banned, which also works through a Cloudflare tunnel.
  - Fixed: proxy headers (Cf-Connecting-Ip, X-Forwarded-For) were believed from anyone, which let an
    attacker fake their address to dodge the lockout. Now only trusted proxies count (Settings → Security).
  - Settings → Security has ready-to-use CrowdSec, fail2ban and ufw instructions with this PC's paths.

## 1.13.0 — 2026-12-10
- New Requirements page: everything macenc needs or can use (Python, FFmpeg with NVENC, NVIDIA driver,
  systemd, SSH, Poppler, Radarr/Sonarr, Plex, AI server, SearXNG, mail), checked live on this PC, with
  install commands for Ubuntu/Debian, Fedora and Arch. Also: `python3 macenc_requirements.py`.

## 1.12.0 — 2026-12-10
- New TV Shows page (from Sonarr): posters, description, network, years, rating, still airing or ended,
  seasons with episodes on disk, size, and how many episodes are encoded / waiting / queued / encoding.
  Search, filter, sort (incl. most episodes waiting, most space saved), 25 / 50 / 100 per page.
- Per show: "Encode waiting episodes" queues all of them, Rescan in Plex, IMDb, open in Sonarr, and Delete
  (all episodes through Sonarr, then queue clean-up and Plex rescan; type DELETE to confirm).

## 1.11.0 — 2026-12-10
- New Movies page (from Radarr): poster thumbnails (PNG, cached), description, runtime, rating, genres,
  collection, file details (resolution, codec, HDR, audio, subtitles, size) and macenc status.
  Search, filter by status or resolution, sort (title, added, size, year, rating, space saved),
  25 / 50 / 100 per page.
- Per movie: Encode next, Rescan in Plex, Trailer, IMDb, open in Radarr, and Delete. Delete removes the
  files through Radarr (optionally blocking a re-download), takes it off the encode queue and asks Plex
  to rescan. It needs you to type DELETE.
- Settings → Library → Movie list: thumbnails on/off, thumbnail size, movies per page.

## 1.10.0 — 2026-12-10
- Audio: optional extra stereo AAC 192k track, made from the main track, when a file has only
  surround audio (off by default).

## 1.9.0 — 2026-12-10
- Settings is split into menus: Library, Encoding, GPUs & machines, Integrations, Notifications,
  Electricity, General and Account. The last menu you opened is remembered.

## 1.8.0 — 2026-12-10
- Encoding presets: Smaller files, Balanced (recommended, unchanged from before), Best quality, or Custom
  (quality level and bitrate cap per resolution). Skip threshold and minimum saving are adjustable.
- Audio: choose languages, when to keep the original-language track, how to handle lossless audio
  (convert, smaller, keep), and whether to keep commentary tracks (now dropped by default).
- Subtitles: choose languages, untagged, SDH, picture-based, or forced only.
- Converted audio tracks are named after their new format (e.g. "EAC3 5.1") instead of the old one.

## 1.7.0 — 2026-12-10
- AI helper: pick a server type (llama.cpp, Ollama, LM Studio, vLLM, OpenAI, OpenRouter, Groq or custom),
  enter its address and API key or token, and "Find models" lists what the server offers.
  A warning shows when the server is on the internet.
- Plex: "Sign in with Plex" gets a token without hunting for it, and "Find my servers" lists your
  servers' addresses to pick from. Plex in Docker works through pathmap.conf.

## 1.6.1 — 2026-12-10
- AI helper: no model-specific settings left in the code; "answer without thinking" is now the ai.no_thinking option.

## 1.6.0 — 2026-12-10
- Portable: runs from any folder (paths come from where it's installed), generic defaults for new installs.
- install.sh (requirement checks, services, `mediaenc` command) and uninstall.sh; README.md.
- "Getting started" checklist on the dashboard for new installs.
- AI helper and Radarr/Sonarr connections set on the Settings page (any OpenAI-compatible AI server).

## 1.5.0 — 2026-12-10
- Choose the temp encode folder (Settings → Temp encode folder); default stays /mnt/nvme_data/macenc/tmp.
- About page with version, owner and credits.
- Version number shown in the dashboard header.

## 1.4.0 — 2026-12-10
- Any number of GPUs: "Detect GPUs" lists every NVIDIA card on a machine; tick one to make it a worker.
- Add other machines over SSH, with step-by-step setup instructions, a connection test, and macenc's own SSH key
  (a password can be used once to install the key; it is never saved).
- Each GPU starts, pauses, stops and auto-starts on its own; GPUs are pinned by UUID.

## 1.3.0 — 2026-12-10
- Ask AI tab: local AI (Qwen on the GTX 1080 Ti) with web search through SearXNG.
- Electricity: measured GPU power, time-of-day prices, cost per file, today, week, month and total.

## 1.2.0 — 2026-12-10
- Settings page and config.json: watch folders (+ to add), scan and full rescan, backlog order, Plex refresh,
  daily email, password change.
- Queue moved to a SQLite database; files changed after encoding are re-queued.

## 1.1.0 — 2026-12-10
- Web dashboard: login, workers, progress, queue, backlog, CPU/RAM/GPU stats, log.

## 1.0.0 — 2026-12-09
- HEVC NVENC re-encoder (encode.sh, mediaenc) with two GPU workers, queue and backlog, Radarr/Sonarr hooks.
