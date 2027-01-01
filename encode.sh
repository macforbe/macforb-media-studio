#!/bin/bash
# Shrink movies/TV with HEVC NVENC, keeping resolution (or, for files whose video is already
# small, only shrink the lossless audio: "audio-only", since 1.20.0).
# Music files (features/music.py, since 1.43.0) are re-encoded on the CPU to the format chosen in
# Settings → Music (Opus 192k by default, or AAC/MP3/FLAC since 1.44.0); no GPU needed.
# Flow per file: encode to temp -> verify -> delete (or keep) original -> copy new
# file to original folder (same name) -> verify copy -> delete temp.
#
# One process per GPU ("worker"), all taking files from the same queue and backlog;
# a claim file stops two workers picking the same file. Workers and machines are
# set on the dashboard's Settings page (config.json -> workers / machines):
#   a GPU in this PC: encoded here, pinned to that GPU by its UUID
#   a GPU on another machine: the source is copied there over SSH, encoded, and
#   copied back; checking and replacing the original always happen here.
#
# Control with `mediaenc`. Manual: WORKER=ccs ./encode.sh [candidates.tsv] [max_files]
# (DRY_RUN=1 keeps originals, ONESHOT=1 exits instead of waiting for new files)
#
# Safe to stop at any time (SIGTERM / `mediaenc stop`):
#   - during an encode/copy: the partial file is deleted; that file restarts next run
#   - during the replace step: the step finishes first, then it exits
set -uo pipefail

HERE=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)   # the program folder
DATA=$(python3 -I "$HERE/macenc_core.py" data-dir) || { echo "can't find the data folder" >&2; exit 1; }   # settings and data
WORKER="${WORKER:-local}"
WENV=$(python3 -I "$HERE/macenc_core.py" worker-env "$WORKER") || { echo "unknown worker $WORKER" >&2; exit 1; }
eval "$WENV"   # KIND (local/remote), GPU_UUID, GPU_LABEL, MACHINE, CPU_ONLY; remote: RMT_SSH, rmt_ssh, RMT_TMP
CPU_ONLY=${CPU_ONLY:-0}   # 1 = the CPU-only music worker (1.46.0): no graphics card, only music
LIST="${1:-$DATA/candidates.tsv}"
MAX="${2:-999999}"
STATE=$DATA/state                    # shared: claims/, pick.lock, last-scan
WSTATE=$STATE/$WORKER                # this worker: current.tsv, progress, pending-replace, idle, stop-after
CLAIMS=$STATE/claims
TMP=$TMP_ROOT/$WORKER                # temp folder: Settings → Temp encode folder
QDIR=$DATA/queue                   # inbox: one file path per line
LOG=$DATA/encode.log
DONE=$DATA/done.tsv                  # path, old size, new size
SKIP=$DATA/skipped.tsv               # path, reason
mkdir -p "$TMP" "$WSTATE" "$CLAIMS" "$QDIR"; touch "$DONE" "$SKIP"

# Rotate encode.log at 20 MB (one old copy, encode.log.1), like the security logs.
# Two workers may both see the limit at once; mv is harmless either way — the next
# tee simply starts a fresh log. (1.48.6)
log() {
  if [ -f "$LOG" ] && [ "$(stat -c%s -- "$LOG" 2>/dev/null || echo 0)" -ge 20971520 ]; then
    mv -f -- "$LOG" "$LOG.1" 2>/dev/null || true
  fi
  echo "$(date '+%F %T') [$WORKER] $*" | tee -a "$LOG"
}
probe() { ffprobe -v error -select_streams v:0 -show_entries "$1" -of default=nw=1:nk=1 "$2" </dev/null | head -1; }
# Length of the main video track in seconds (not the whole file: a subtitle track that runs past
# the end would make a good encode look too short). Falls back to the whole file's length.
dur() {
  local length
  length=$(python3 -I "$HERE/macenc_core.py" video-length "$1" </dev/null 2>/dev/null)
  [ -n "$length" ] || length=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$1" </dev/null)
  echo "$length"
}

if [ "$CPU_ONLY" = 1 ]; then
  # The CPU-only music worker: no graphics card at all, and a lower priority so the PC stays responsive
  # and the GPU workers' own CPU work (decoding, copying) comes first.
  export CUDA_VISIBLE_DEVICES=""
  renice -n 10 $$ >/dev/null 2>&1
elif [ "$KIND" = local ]; then
  # Pin to this worker's GPU only (cards that aren't ticked are never used)
  [ -n "$GPU_UUID" ] || { echo "no GPU chosen for worker $WORKER" >&2; exit 1; }
  nvidia-smi -L | grep -q "$GPU_UUID" || { echo "GPU $GPU_UUID ($GPU_LABEL) not found" >&2; exit 1; }
  export CUDA_VISIBLE_DEVICES="$GPU_UUID"
fi
# on a remote machine the GPU is chosen per ffmpeg run (empty = the first GPU there)
RMT_ENV=""; [ -n "$GPU_UUID" ] && RMT_ENV="CUDA_VISIBLE_DEVICES=$GPU_UUID "

# ---- stop handling --------------------------------------------------------
STOPREQ=0; FFPID=""; CRITICAL=0
# A wait we can be interrupted out of, so a stop request is noticed right away instead of at the
# top of the next loop pass. (1.43.1) An idle worker used to sit in `sleep 30 & wait` and a busy
# one in `flock`, and neither saw STOPREQ until it finished waiting — with TimeoutStopSec=30min a
# restart could hang for half an hour. Sleeping in a loop of short waits makes the signal land.
nap() { local left=${1:-30}; while [ "$left" -gt 0 ] && [ "$STOPREQ" != 1 ]; do sleep 1; left=$((left-1)); done; }
on_term() {
  STOPREQ=1
  if [ "$CRITICAL" = 0 ] && [ -n "$FFPID" ]; then
    kill -INT "$FFPID" 2>/dev/null
    # the remote ffmpeg does not see our signal: stop it explicitly
    [ "$KIND" = remote ] && rmt_ssh "pkill -INT -F $RMT_TMP/ffmpeg.pid" </dev/null 2>/dev/null
  fi
}
trap on_term TERM INT
cleanup_exit() { release_claim; rm -f "$WSTATE/current.tsv" "$WSTATE/progress" "$WSTATE/idle"; log "Stopped. $1"; exit 0; }

# Run a command in the background so a stop request is handled immediately.
# The functions given to it must `exec` their program, so FFPID is that program
# (a signal then reaches it), and set their own stdin (a background job gets /dev/null).
run_bg() {
  "$@" &
  FFPID=$!
  wait "$FFPID"; local rc=$?
  # wait returns early when a signal arrives; make sure it has really exited
  while kill -0 "$FFPID" 2>/dev/null; do wait "$FFPID"; rc=$?; done
  FFPID=""
  return $rc
}
ff_local() {
  exec ffmpeg -hide_banner -nostdin -loglevel error -y -progress "$WSTATE/progress" -stats_period 5 "$@" 2>> "$LOG"
}
ff_remote() {  # same, on the remote machine; progress comes back over the SSH pipe
  exec "${RMT_SSH[@]}" "echo \$\$ > $RMT_TMP/ffmpeg.pid; exec env ${RMT_ENV}nice -n 10 ffmpeg -hide_banner -nostdin -loglevel error -y -progress pipe:1 -stats_period 5 $(printf '%q ' "$@")" \
    </dev/null > "$WSTATE/progress" 2>> "$LOG"
}
# RUN_KIND: where this file's ffmpeg runs; an audio-only shrink always runs here (no GPU needed)
run_ff() { run_bg "ff_${RUN_KIND:-$KIND}" "$@"; }
rmt_upload()   { exec "${RMT_SSH[@]}" "cat > $1" < "$2"; }     # $1=remote file, $2=local
rmt_download() { exec "${RMT_SSH[@]}" "cat $1" < /dev/null > "$2"; }

# ---- claims: one worker per file ---------------------------------------------
CLAIM=""
claim_file() { echo "$CLAIMS/$(printf '%s' "$1" | md5sum | cut -c1-32)"; }
try_claim() {   # $1=source path; fails if another worker has it
  local c; c=$(claim_file "$1")
  # the single-GPU encode.sh from before workers kept its current file here
  [ -f "$STATE/current.tsv" ] && [ "$(cut -f1 "$STATE/current.tsv")" = "$1" ] && return 1
  if ( set -o noclobber; printf '%s\t%s\n' "$WORKER" "$1" > "$c" ) 2>/dev/null; then CLAIM=$c; return 0; fi
  return 1
}
release_claim() { [ -n "$CLAIM" ] && rm -f -- "$CLAIM"; CLAIM=""; }
# Drop claims this worker left behind when it was killed.
grep -l "^$WORKER"$'\t' "$CLAIMS"/* 2>/dev/null | xargs -r rm -f --

# Put a finished encode back in place of the original (never interrupted).
replace() {  # $1=encoded file in TMP, $2=original path, $3=final path (same, or .mkv)
  local out="$1" src="$2" dest="${3:-$2}"
  CRITICAL=1
  printf '%s\t%s\t%s\n' "$out" "$src" "$dest" > "$WSTATE/pending-replace"
  # Keep originals (1.32.0, a setting, off by default): a feature may move the original into a hidden folder on
  # its own drive instead (features/keep_originals.py). If it doesn't (exit 1), the original is deleted as before.
  python3 -I "$HERE/macenc_core.py" keep-original "$src" "$dest" "$(stat -c%s "$out")" </dev/null 2>>"$LOG" || rm -f -- "$src"
  if cp -- "$out" "$dest.part" && cmp -s -- "$out" "$dest.part" && mv -- "$dest.part" "$dest"; then
    rm -f -- "$out" "$WSTATE/pending-replace"
    CRITICAL=0; return 0
  fi
  CRITICAL=0; return 1
}

# ---- recover from an interrupted earlier run --------------------------------
# (state from before workers existed lived directly in $STATE; the local worker adopts it)
if [ "$WORKER" = local ]; then
  [ -f "$STATE/pending-replace" ] && mv "$STATE/pending-replace" "$WSTATE/"
  rm -f "$STATE/current.tsv" "$STATE/progress" "$STATE/idle" "$STATE/stop-after"
  # (only in macenc's own temp folder: a folder you chose may hold other files)
  [ "$TMP_ROOT" = "$DATA/tmp" ] && find "$TMP_ROOT" -maxdepth 1 -type f ! -name 'DRYRUN-*' -delete
fi
if [ -f "$WSTATE/pending-replace" ]; then
  IFS=$'\t' read -r P_OUT P_SRC P_DEST < "$WSTATE/pending-replace"
  if [ -s "$P_OUT" ]; then
    log "Recovering interrupted replace: $P_SRC"
    rm -f -- "${P_DEST:-$P_SRC}.part"
    replace "$P_OUT" "$P_SRC" "${P_DEST:-$P_SRC}" || { log "!!! Recovery copy failed; encoded file kept at $P_OUT"; exit 1; }
  else
    rm -f "$WSTATE/pending-replace"
  fi
fi
# Anything else in TMP is a half-finished encode from a stopped run (or a dry-run test).
find "$TMP" -maxdepth 1 -type f ! -name 'DRYRUN-*' -delete
rm -f "$WSTATE/stop-after" "$WSTATE/idle"

# Remote worker: clear out the scratch folder (and any ffmpeg left from a dropped connection).
rmt_clean() {
  rmt_ssh "mkdir -p $RMT_TMP; pkill -KILL -F $RMT_TMP/ffmpeg.pid 2>/dev/null; find $RMT_TMP -maxdepth 1 -type f -delete" </dev/null 2>> "$LOG"
}
rmt_online() { rmt_ssh true </dev/null 2>/dev/null; }
OFFLINE_LOGGED=0
wait_online() {  # remote worker: block (interruptibly) until $MACHINE answers
  [ "$KIND" = remote ] || return 0
  while ! rmt_online; do
    [ "$STOPREQ" = 1 ] && return 1
    [ "$OFFLINE_LOGGED" = 0 ] && { log "$MACHINE not reachable – retrying every 5 min"; OFFLINE_LOGGED=1; }
    touch "$WSTATE/offline"
    nap 300                                  # interruptible: a stop request ends the wait at once
  done
  [ "$OFFLINE_LOGGED" = 1 ] && log "$MACHINE reachable again"
  OFFLINE_LOGGED=0; rm -f "$WSTATE/offline"
  return 0
}

if [ "$KIND" = remote ]; then
  wait_online || cleanup_exit ""
  rmt_clean
fi
# Can this GPU encode AV1? (NVIDIA RTX 40-series and newer can; the 20- and 30-series can't.)
# A 0.2-second test encode, saved in state/<worker>/av1 for macenc_core.py (which codec to use,
# Settings → Encoding → AV1) and for the dashboard.
AV1_TEST="ffmpeg -hide_banner -nostdin -v error -f lavfi -i testsrc2=s=320x240:d=0.2 -pix_fmt p010le -c:v av1_nvenc -f null -"
if [ "$CPU_ONLY" = 1 ]; then
  echo 0 > "$WSTATE/av1"                  # no graphics card: nothing to test
elif [ "$KIND" = remote ]; then
  rmt_ssh "env ${RMT_ENV}timeout 60 $AV1_TEST" </dev/null >/dev/null 2>&1 && echo 1 > "$WSTATE/av1" || echo 0 > "$WSTATE/av1"
else
  timeout 60 $AV1_TEST </dev/null >/dev/null 2>&1 && echo 1 > "$WSTATE/av1" || echo 0 > "$WSTATE/av1"
fi
[ "$(cat "$WSTATE/av1")" = 1 ] && log "This GPU can encode AV1."
rm -f "$WSTATE/gpu-fault"                 # a fresh start: forget an earlier GPU fault
log "=== Started ($GPU_LABEL) ==="
n=0
# ---- where the next file comes from -----------------------------------------
# 1) the queue folder (new downloads: `mediaenc add`, `mediaenc scan`, arr hook)
# 2) the backlog list (candidates.tsv)
# 3) nothing left: wait for new files to be queued
# Ask macenc_core.py for the next file (queue database first, then the backlog in the
# order set on the Settings page). It skips claimed files and files still being imported.
next_item_locked() {
  QUEUED=0; AUDIO_ONLY=0; MUSIC=0
  local out info
  # "audio": this encode.sh can do audio-only shrinks (AUDIO lines) and music encodes (MUSIC lines);
  # an older one isn't offered them
  while out=$(python3 -I "$HERE/macenc_core.py" pick "$WORKER" "$LIST" audio </dev/null 2>>"$LOG"); [ -n "$out" ]; do
    if [[ "$out" == MUSIC$'\t'* ]]; then
      # a music file from the music folders (features/music.py): re-encode the whole file to the chosen format.
      # Always on a local worker: there is no audio GPU encoder, so a remote machine wouldn't help.
      # (SRC is still the previous file's value here, so log the one just picked)
      # There is no audio GPU encoder, so a remote machine would be offered a file it cannot do and
      # would ask for it again every 60 seconds forever. It has nothing else to do with music either,
      # so leave the queue to the local workers instead of spinning. (1.43.1)
      [ "$KIND" = local ] || { continue; }
      SRC=${out#MUSIC$'\t'}
      [ -f "$SRC" ] || { log "MUSIC skip (file not found): $SRC"; continue; }
      try_claim "$SRC" || { log "MUSIC skip (another worker is on it): $SRC"; continue; }
      MUSIC=1; QUEUED=1; RES=audio
      log "QUEUE picked up: $SRC"
      return 0
    fi
    if [[ "$out" == AUDIO$'\t'* ]]; then
      # video already small and HEVC, but big lossless audio: shrink only the audio (audio_shrink.py)
      SRC=${out#AUDIO$'\t'}
      [ -f "$SRC" ] || continue
      try_claim "$SRC" || return 1
      AUDIO_ONLY=1; RES=audio
      return 0
    fi
    if [[ "$out" == QUEUE$'\t'* ]]; then
      SRC=${out#QUEUE$'\t'}
      if [ ! -f "$SRC" ]; then log "QUEUE skip (file not found): $SRC"; continue; fi
      try_claim "$SRC" || { log "QUEUE skip (another GPU is on it): $SRC"; continue; }
      info=$(python3 -I "$HERE/check.py" "$SRC" --audio-ok </dev/null)
      if [[ "$info" == SKIP* ]]; then
        log "QUEUE skip (${info#SKIP$'\t'}): $SRC"
        # remember it, so the next hourly scan doesn't queue the same file again
        python3 -I "$HERE/macenc_core.py" checked-small "$SRC" </dev/null 2>>"$LOG"
        release_claim; continue
      fi
      if [[ "$info" == AUDIO$'\t'* ]]; then
        AUDIO_ONLY=1; info=${info#AUDIO$'\t'}
      fi
      RES=${info%%$'\t'*}; QUEUED=1
      log "QUEUE picked up: $SRC"
      return 0
    fi
    IFS=$'\t' read -r _KIND RES _HDR _BR SRC <<< "$out"
    # an answer without a file must never be "encoded": in Dec 2026 one did that 4,796 times (1.69.0)
    [ -n "$SRC" ] || { log "No file in the next item, waiting: $out"; return 1; }
    try_claim "$SRC" && return 0
    return 1   # lost a race for this file; the loop asks again after a short wait
  done
  return 1
}
next_item() {  # only one worker at a time takes from the queue/backlog
  local rc tries=0
  # (1.43.1) `flock 4` blocked here until the OTHER worker released the lock, so a stop request was
  # not noticed and a restart could hang for TimeoutStopSec. Waiting in nap() instead lets a stop end
  # the wait at once; the tries cap keeps a contended lock from spinning indefinitely.
  exec 4> "$STATE/pick.lock"
  until flock -n 4; do
    if [ "$STOPREQ" = 1 ]; then exec 4>&-; return 1; fi
    tries=$((tries + 1))
    [ "$tries" -ge 900 ] && { exec 4>&-; return 1; }   # 30 min: give up rather than spin forever
    nap 2
  done
  next_item_locked; rc=$?
  exec 4>&-
  return $rc
}
skip_file() { printf '%s\t%s\n' "$SRC" "$1" >> "$SKIP"; }
# Connection trouble is not the file's fault: put it in the queue so a GPU picks it up again.
retry_later() { printf '%s\n' "$SRC" > "$QDIR/retry-$(date +%s%N)"; }
# A file's own failure (not a GPU fault): record it. Retry a few times, then
# quarantine it — and, if switched on, ask Radarr/Sonarr to download it again (1.49.0).
note_failure() {
  local verdict
  verdict=$(python3 -I "$HERE/macenc_core.py" record-failure "$SRC" "$1" </dev/null 2>>"$LOG") || verdict=skip
  case "$verdict" in
    retry)      log "FAIL $1 – will retry (attempt recorded)"; retry_later ;;
    quarantine) log "Quarantined after repeated failures ($1)"
                python3 -I "$HERE/macenc_core.py" quarantine-arr "$SRC" </dev/null 2>>"$LOG" || true
                skip_file "quarantined ($1)" ;;
    *)          skip_file "$1" ;;
  esac
}

# Is the GPU itself working? (1.26.0) After ffmpeg fails, a 3-frame test encode tells a bad file apart from a
# GPU or driver fault (like "cuInit failed: CUDA_ERROR_UNKNOWN" after the driver crashed). A GPU fault must
# never mark files as failed: on 2026-12-13 one did that to 54 files in a minute.
GPU_FAULTS=0
gpu_selftest() {
  local test="ffmpeg -hide_banner -loglevel error -f lavfi -i color=black:s=320x240:d=0.2 -frames:v 3 -c:v hevc_nvenc -f null -"
  if [ "${RUN_KIND:-$KIND}" = remote ]; then rmt_ssh "timeout 60 ${RMT_ENV}$test" </dev/null >/dev/null 2>&1
  else timeout 60 bash -c "$test" </dev/null >/dev/null 2>&1; fi
}

IDLE_LOGGED=0; TEMP_HELD=0
while true; do
  release_claim
  [ "$n" -ge "$MAX" ] && break
  [ "$STOPREQ" = 1 ] && cleanup_exit "Will continue from the next file on start."
  if [ -f "$WSTATE/stop-after" ]; then rm -f "$WSTATE/stop-after"; cleanup_exit "Finished current file as requested."; fi
  wait_online || continue
  # (1.51.0) Disk-aware pause: never start an encode the temp folder can't hold.
  # Idle-wait instead, then resume only above the higher resume level (no flapping).
  read -r TEMP_PAUSE TEMP_RESUME < <(python3 -I "$HERE/macenc_core.py" temp-min-free </dev/null 2>>"$LOG")
  if [ -n "${TEMP_PAUSE:-}" ] && [ -n "${TEMP_RESUME:-}" ]; then
    TEMP_FREE=$(df -Pk -- "$TMP" 2>/dev/null | awk 'NR==2 {print int($4 / 1048576)}')
    TEMP_LIMIT=$TEMP_PAUSE; [ "$TEMP_HELD" = 1 ] && TEMP_LIMIT=$TEMP_RESUME
    if [ -n "${TEMP_FREE:-}" ] && [ "$TEMP_FREE" -lt "$TEMP_LIMIT" ]; then
      [ "$TEMP_HELD" = 0 ] && log "Low temp space: ${TEMP_FREE} GB free in $TMP (pausing below ${TEMP_PAUSE} GB, resumes at ${TEMP_RESUME} GB)"
      TEMP_HELD=1; touch "$WSTATE/idle"; nap 30; continue
    fi
    TEMP_HELD=0
  fi
  if ! next_item; then
    # Backlog finished: stay running and wait for new downloads to be queued.
    [ "${ONESHOT:-0}" = 1 ] && break
    [ "$IDLE_LOGGED" = 0 ] && { log "Backlog done – waiting for new files in the queue"; IDLE_LOGGED=1; }
    touch "$WSTATE/idle"
    rm -f "$WSTATE/current.tsv" "$WSTATE/progress" "$WSTATE/phase"   # nothing is being encoded now
    nap 30                                  # interruptible: a stop request ends the wait at once
    continue
  fi
  rm -f "$WSTATE/idle"; IDLE_LOGGED=0

  # Skip Dolby Vision (re-encode would break it)
  if ffprobe -v error -show_streams "$SRC" </dev/null 2>/dev/null | grep -qi 'dovi\|DOVI configuration'; then
    skip_file "dolby vision"; continue
  fi
  TRC=$(probe stream=color_transfer "$SRC")
  HDR=0; [[ "$TRC" == smpte2084 || "$TRC" == arib-std-b67 ]] && HDR=1

  # Quality targets (lower CQ = better/larger). Max-rate caps keep files small.
  # quality from Settings → Encoding (preset or custom): CQ, bitrate cap, minimum saving %
  # CODEC: av1 when Settings → Encoding allows it and this GPU passed the AV1 test, else hevc
  # (the CQ and bitrate cap are then already on the AV1 scale)
  # STYLE: "animation" for animated films/shows (stronger compression, Settings → Encoding)
  read -r CQ MAXR MINSAVE CODEC STYLE < <(python3 -I "$HERE/macenc_core.py" quality "$RES" "$HDR" "$WORKER" "$SRC" </dev/null)
  [ -n "${MINSAVE:-}" ] || { CQ=28; MAXR=6000k; MINSAVE=15; CODEC=hevc; }
  [ "${CODEC:-}" = av1 ] || CODEC=hevc
  RUN_KIND=$KIND
  if [ "$MUSIC" = 1 ]; then
    # a music file (features/music.py): the whole file becomes the chosen format. The bitrate,
    # minimum saving, file type and encoder come from Settings → Music, and it runs on this PC's CPU.
    read -r MAXR MINSAVE MCONTAINER < <(python3 -I "$HERE/macenc_core.py" music-preset </dev/null)
    MENCODER=$(python3 -I "$HERE/macenc_core.py" music-encoder </dev/null)
    [[ "$MAXR" =~ ^[0-9]+k$ ]] || MAXR=192k
    [[ "$MINSAVE" =~ ^[0-9]+$ ]] || MINSAVE=20
    # anything unexpected falls back to the default, Opus in .opus
    [[ "${MCONTAINER:-}" =~ ^(opus|m4a|mp3|flac)$ ]] || MCONTAINER=opus
    [[ "${MENCODER:-}" =~ ^(libopus|aac|libmp3lame|flac)$ ]] || { MENCODER=libopus; MCONTAINER=opus; }
    RUN_KIND=local          # audio needs no GPU: music always encodes on the worker's own CPU
  elif [ "$AUDIO_ONLY" = 1 ]; then
    # only the audio changes: a smaller saving is still worth keeping, and it runs on this PC
    MINSAVE=$(python3 -I "$HERE/macenc_core.py" setting encode.audio_only_min_saving "$SRC" </dev/null)   # (TV may have its own)
    [[ "$MINSAVE" =~ ^[0-9]+$ ]] || MINSAVE=5
    RUN_KIND=local
  fi

  # Output is always MKV: it holds every subtitle type (Blu-ray PGS etc.) and
  # language tags. Non-MKV originals (.m2ts/.mp4/...) become "<same name>.mkv".
  # Music gets the file type of its format instead: .opus, .m4a (AAC), .mp3 or .flac.
  if [ "$MUSIC" = 1 ]; then
    EXT="$MCONTAINER"; DEST="${SRC%.*}.$EXT"
  else
    EXT=mkv; DEST="${SRC%.*}.mkv"
  fi
  PFX=""; [ "${DRY_RUN:-0}" = 1 ] && PFX="DRYRUN-"
  OUT="$TMP/$PFX$(basename "${SRC%.*}").$EXT"
  COLOR=()
  [ $HDR = 1 ] && [ "$AUDIO_ONLY" = 0 ] && COLOR=(-color_primaries bt2020 -color_trc "$TRC" -colorspace bt2020nc)

  # Streams to keep + audio conversions (Settings → Audio / Subtitles). See streams.py.
  # Music files skip this: the whole file becomes one audio stream.
  if [ "$MUSIC" = 1 ]; then
    MAP=(-c copy)
  else
    mapfile -t SEL < <(python3 -I "$HERE/streams.py" "$SRC" "$EXT" </dev/null)
    if [ ${#SEL[@]} -eq 0 ]; then
      skip_file "probe failed"; continue
    fi
    MAP=(-c copy "${SEL[@]}")
  fi

  # Speed (Settings → Encoding → Encoding speed, features/speed.py): NVENC preset + multipass.
  # Default p5 + quarter-res multipass: 2x faster than p7 at the same size (benchmarked).
  read -r NV_PRESET NV_MULTIPASS < <(python3 -I "$HERE/macenc_core.py" encoder-preset </dev/null)
  [[ "${NV_PRESET:-}" =~ ^p[1-7]$ ]] || NV_PRESET=p5
  [[ "${NV_MULTIPASS:-}" =~ ^(qres|fullres|disabled)$ ]] || NV_MULTIPASS=qres
  ENC=(-c:v hevc_nvenc -preset "$NV_PRESET" -tune hq -profile:v main10
       -rc vbr -cq "$CQ" -b:v 0 -maxrate "$MAXR" -bufsize "$MAXR"
       -spatial_aq 1 -temporal_aq 1 -rc-lookahead 32 -bf 4 -multipass "$NV_MULTIPASS")
  # AV1: the same settings for the AV1 encoder (10-bit comes from the p010le input)
  [ "$CODEC" = av1 ] && ENC=(-c:v av1_nvenc -preset "$NV_PRESET" -tune hq
       -rc vbr -cq "$CQ" -b:v 0 -maxrate "$MAXR" -bufsize "$MAXR"
       -spatial-aq 1 -temporal-aq 1 -rc-lookahead 32 -multipass "$NV_MULTIPASS")
  # audio-only shrink: the video is copied exactly as it is
  [ "$AUDIO_ONLY" = 1 ] && ENC=(-c:v copy)
  # music: no video stream at all, one audio stream in the chosen format. Tags are kept (-map_metadata 0).
  # The audio options (encoder, bitrate or FLAC level, sample rate, channels) come from
  # Settings → Encoding → Music via music-args (1.45.0), one per line.
  if [ "$MUSIC" = 1 ]; then
    # (1.48.1) Tell music-args how many channels the source has, so a 5.1(side) file is
    # downmixed to stereo for Opus/MP3 instead of failing. Empty/unreadable -> no hint.
    SRC_CH=$(ffprobe -v error -select_streams a:0 -show_entries stream=channels -of default=nw=1:nk=1 "$FF_IN" </dev/null | head -1)
    [[ "$SRC_CH" =~ ^[0-9]+$ ]] || SRC_CH=""
    if [ -n "$SRC_CH" ]; then
      mapfile -t MARGS < <(python3 -I "$HERE/macenc_core.py" music-args "$SRC_CH" </dev/null)
    else
      mapfile -t MARGS < <(python3 -I "$HERE/macenc_core.py" music-args </dev/null)
    fi
    if [ ${#MARGS[@]} -lt 2 ] || [ "${MARGS[0]}" != "-c:a" ]; then
      MARGS=(-c:a libopus -b:a 192k)        # the settings couldn't be read: the default, Opus 192k
    fi
    ENC=(-vn "${MARGS[@]}" -map_metadata 0)
  fi

  # Save the original's video/audio details for the report before it can be replaced.
  python3 -I "$HERE/media_report.py" remember "$SRC" </dev/null 2>/dev/null
  if [ "$MUSIC" = 1 ]; then
    D1=$(python3 -I "$HERE/macenc_core.py" music-length "$SRC" </dev/null 2>/dev/null)
  else
    D1=$(dur "$SRC")
  fi
  printf '%s\t%s\t%s\t%s\n' "$SRC" "$D1" "$(date +%s)" "$RES" > "$WSTATE/current.tsv"
  : > "$WSTATE/progress"

  if [ "$RUN_KIND" = remote ]; then
    # Copy the source to $MACHINE (fixed names there: no quoting of titles needed).
    IN="$RMT_TMP/in.${SRC##*.}"; ROUT="$RMT_TMP/out.mkv"
    rmt_clean
    echo upload > "$WSTATE/phase"
    log "UPLOAD $(numfmt --to=iec "$(stat -c%s "$SRC")") to $MACHINE: $SRC"
    run_bg rmt_upload "$IN" "$SRC"; rc=$?
    [ "$STOPREQ" = 1 ] && { rmt_clean; cleanup_exit "Upload interrupted; this file restarts on next start."; }
    if [ $rc -ne 0 ] || [ "$(rmt_ssh "stat -c%s $IN" </dev/null 2>/dev/null)" != "$(stat -c%s "$SRC")" ]; then
      log "Upload failed – will retry this file later"; retry_later; continue
    fi
    FF_IN="$IN"; FF_OUT="$ROUT"
  else
    FF_IN="$SRC"; FF_OUT="$OUT"
  fi

  echo encode > "$WSTATE/phase"
  if [ "$MUSIC" = 1 ]; then
    # music: CPU encode to the chosen format; no GPU, no hwaccel, no color conversion
    log "ENCODE [music $MCONTAINER$([ "$MENCODER" = flac ] || echo " $MAXR")] $SRC"
    run_ff -i "$FF_IN" "${ENC[@]}" "$FF_OUT"
    rc=$?
  elif [ "$AUDIO_ONLY" = 1 ]; then
    log "ENCODE [audio only] $SRC"
    run_ff -i "$FF_IN" "${MAP[@]}" -map_metadata 0 -map_chapters 0 "${ENC[@]}" "$FF_OUT"
    rc=$?
  else
    # STYLE: animation, title-best, title-smaller (quality chosen on the title's page), or normal
    log "ENCODE [$RES hdr=$HDR cq=$CQ$([ "$CODEC" = av1 ] && echo " av1")$([ -n "${STYLE:-}" ] && [ "$STYLE" != normal ] && echo " $STYLE")$([ "$NV_PRESET" != p5 ] && echo " $NV_PRESET")] $SRC"
    # Full-GPU pipeline first; CPU-decode fallback for formats the GPU can't decode.
    run_ff -hwaccel cuda -hwaccel_output_format cuda -i "$FF_IN" \
      "${MAP[@]}" -map_metadata 0 -map_chapters 0 \
      -vf scale_cuda=format=p010le "${ENC[@]}" "${COLOR[@]}" "$FF_OUT"
    rc=$?
  fi
  if [ $rc -ne 0 ] && [ "$STOPREQ" = 0 ] && [ "$AUDIO_ONLY" = 0 ] && [ "$MUSIC" = 0 ]; then
    if [ "$RUN_KIND" = remote ] && ! rmt_online; then log "Lost connection to $MACHINE – will retry this file later"; retry_later; continue; fi
    log "GPU decode failed, retrying with CPU decode"
    run_ff -i "$FF_IN" "${MAP[@]}" -map_metadata 0 -map_chapters 0 \
      -pix_fmt p010le "${ENC[@]}" "${COLOR[@]}" "$FF_OUT"
    rc=$?
  fi
  if [ "$STOPREQ" = 1 ]; then
    rm -f -- "$OUT"; [ "$RUN_KIND" = remote ] && rmt_clean
    cleanup_exit "Partial encode discarded; this file restarts on next start."
  fi
  if [ "$RUN_KIND" = remote ] && [ $rc -ne 0 ] && ! rmt_online; then
    log "Lost connection to $MACHINE – will retry this file later"; retry_later; continue
  fi
  if [ $rc -ne 0 ]; then
    rm -f "$OUT"; [ "$RUN_KIND" = remote ] && rmt_clean
    # (1.48.1) Music, audio-only and CPU-only encodes use no GPU, so the NVENC self-test
    # says nothing about them — and on a CPU worker it must fail, because the GPU is hidden
    # (CUDA_VISIBLE_DEVICES=""). Those failures are this file's, not the GPU's: skip them
    # below instead of counting them as GPU faults and stopping the worker.
    if [ "$MUSIC" = 0 ] && [ "$AUDIO_ONLY" = 0 ] && [ "$CPU_ONLY" = 0 ] && ! gpu_selftest; then
      # the GPU can't encode at all: not this file's fault
      GPU_FAULTS=$((GPU_FAULTS + 1))
      log "GPU ERROR (ffmpeg rc=$rc): $GPU_LABEL can't start its encoder (driver or CUDA fault?) – file put back in the queue"
      retry_later
      if [ "$GPU_FAULTS" -ge 3 ]; then
        echo "The encoder wouldn't start 3 times in a row: reboot or check the NVIDIA driver (nvidia-smi), then start this GPU again." > "$WSTATE/gpu-fault"
        cleanup_exit "GPU fault 3 times in a row: stopped so no file is wrongly marked as failed. Reboot or check the driver, then: mediaenc start $WORKER"
      fi
      sleep 300 & wait $!                # give the driver 5 minutes, then try again
      [ "$STOPREQ" = 1 ] && cleanup_exit "Stopped while waiting for the GPU."
      continue
    fi
    note_failure "ffmpeg failed (rc=$rc)"; continue
  fi
  GPU_FAULTS=0

  if [ "$RUN_KIND" = remote ]; then
    echo download > "$WSTATE/phase"
    RSIZE=$(rmt_ssh "stat -c%s $ROUT" </dev/null 2>/dev/null)
    log "DOWNLOAD $(numfmt --to=iec "${RSIZE:-0}") from $MACHINE"
    run_bg rmt_download "$ROUT" "$OUT"; rc=$?
    if [ "$STOPREQ" = 1 ]; then rm -f -- "$OUT"; rmt_clean; cleanup_exit "Download interrupted; this file restarts on next start."; fi
    if [ $rc -ne 0 ] || [ -z "$RSIZE" ] || [ "$(stat -c%s "$OUT" 2>/dev/null)" != "$RSIZE" ]; then
      log "Download failed – will retry this file later"; rm -f -- "$OUT"; retry_later; continue
    fi
    rmt_clean
  fi
  rm -f "$WSTATE/phase"

  if [ ! -s "$OUT" ]; then
    rm -f "$OUT"; note_failure "ffmpeg failed (empty output)"; continue
  fi
  OLD=$(stat -c%s "$SRC"); NEW=$(stat -c%s "$OUT")
  if [ "$MUSIC" = 1 ]; then
    # music: the whole file's length must survive (video_length() can't read an audio-only file)
    D2=$(python3 -I "$HERE/macenc_core.py" music-length "$OUT" </dev/null 2>/dev/null)
  else
    D2=$(dur "$OUT")
  fi
  if ! awk -v a="${D1:-0}" -v b="${D2:-0}" 'BEGIN{d=a-b; if(d<0)d=-d; exit !(d<2)}'; then
    log "FAIL length: original $D1 s, new $D2 s (more than 2 s apart)"; rm -f "$OUT"; skip_file "duration mismatch"; continue
  fi
  if [ "$NEW" -ge $((OLD * (100 - MINSAVE) / 100)) ]; then
    log "SKIP not worth it ($(numfmt --to=iec $OLD) -> $(numfmt --to=iec $NEW))"; rm -f "$OUT"
    skip_file "saving <${MINSAVE}%"; continue
  fi

  # Quality check (Settings → Encoding): compare a sample of the new file with the original.
  # Prints "METHOD SCORE LOW KEEP"; nothing when the check is off. Not needed when only the audio changed.
  if [ "$AUDIO_ONLY" = 0 ] && [ "$MUSIC" = 0 ]; then
    echo check > "$WSTATE/phase"
    read -r QC_METHOD QC_SCORE QC_LOW QC_KEEP < <(python3 -I "$HERE/quality_check.py" "$OUT" "$SRC" "$DEST" </dev/null 2>>"$LOG")
    rm -f "$WSTATE/phase"
    if [ -n "${QC_METHOD:-}" ]; then
      log "QUALITY ${QC_METHOD^^} ${QC_SCORE}$([ "${QC_LOW:-0}" = 1 ] && echo " – below the minimum, flagged for a look")"
      if [ "${QC_KEEP:-encode}" = original ]; then
        log "SKIP quality score too low – original kept"; rm -f "$OUT"; skip_file "quality score ${QC_SCORE}"; continue
      fi
    fi
  fi

  if [ "${DRY_RUN:-0}" = 1 ]; then
    log "DRY_RUN kept original; test file at $OUT ($(numfmt --to=iec $OLD) -> $(numfmt --to=iec $NEW))"
    n=$((n+1)); continue
  fi

  if [ "$DEST" != "$SRC" ] && [ -e "$DEST" ]; then
    log "SKIP $DEST already exists"; rm -f "$OUT"; skip_file "mkv name taken"; continue
  fi
  # Last step before the swap (1.32.0): features that need the original and the encode side by side,
  # like the before/after pictures (features/compare.py). Never stops the encode.
  if [ "$AUDIO_ONLY" = 0 ] && [ "$MUSIC" = 0 ]; then
    echo pictures > "$WSTATE/phase"
    timeout 300 python3 -I "$HERE/macenc_core.py" before-replace "$OUT" "$SRC" "$DEST" </dev/null 2>>"$LOG" | while read -r l; do log "$l"; done
    rm -f "$WSTATE/phase"
  fi
  if replace "$OUT" "$SRC" "$DEST"; then
    printf '%s\t%s\t%s\n' "$DEST" "$OLD" "$NEW" >> "$DONE"
    log "DONE $(numfmt --to=iec $OLD) -> $(numfmt --to=iec $NEW)"
    python3 -I "$HERE/media_report.py" build </dev/null 2>/dev/null   # refresh report.txt
    # let Radarr/Sonarr know the file changed (no-op until the arr stack is set up)
    python3 -I "$HERE/arr_notify.py" "$DEST" </dev/null 2>/dev/null | while read -r l; do log "$l"; done
    # and Plex (only if it's set up on the Settings page)
    python3 -I "$HERE/macenc_core.py" plex-refresh "$DEST" </dev/null 2>/dev/null | while read -r l; do log "$l"; done
    # tag it in Radarr/Sonarr and let Bazarr re-check the subtitles (Settings → Radarr / Bazarr)
    python3 -I "$HERE/after_encode.py" "$DEST" </dev/null 2>/dev/null | while read -r l; do log "$l"; done
  else
    log "!!! COPY BACK FAILED for $SRC – encoded file kept at $OUT. Stopping."
    exit 1
  fi
  n=$((n+1))
done

release_claim
rm -f "$WSTATE/current.tsv" "$WSTATE/progress" "$WSTATE/phase"
[ "$STOPREQ" = 1 ] && log "Stopped."
awk -F'\t' '{o+=$2; s+=$3} END{printf "Total so far: %d files, saved %.1f GB\n", NR, (o-s)/1e9}' "$DONE" | tee -a "$LOG"
