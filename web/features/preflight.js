// Encode preview (features/preflight.py, 1.55.0): pick a queued file or type a path, see the plan.
(() => {
  const dur = seconds => seconds == null ? "–" : `${Math.floor(seconds / 3600)}h ${String(Math.floor(seconds % 3600 / 60)).padStart(2, "0")}m ${String(Math.floor(seconds % 60)).padStart(2, "0")}s`;
  const audioLine = a => `${esc(a.language)} · ${esc(a.codec)} · ${a.channels} channel${a.channels === 1 ? "" : "s"}${a.action === "convert" ? ` → ${esc(a.to || "")}${a.bitrate ? ` (${esc(a.bitrate)})` : ""}` : " · copied"}`;

  async function loadQueue() {
    const select = $("pfQueue");
    try {
      const data = await api("/api/status");
      const queue = data.queue || [];
      select.innerHTML = queue.length
        ? queue.map(q => `<option value="${esc(q.file)}">${esc(q.name || q.file)}</option>`).join("")
        : `<option value="">No files in the queue</option>`;
      if (queue[0]) $("pfPath").value = queue[0].file;
    } catch (e) { select.innerHTML = `<option value="">Queue unavailable</option>`; }
  }

  function verdictText(d) {
    if (d.verdict === "encode") return `Encode — ${d.resolution || ""} ${d.hdr || ""}, now ${d.bitrate_kbps} kbps`;
    if (d.verdict === "audio-only") return `Audio only — video is already small enough, only the audio would be shrunk`;
    if (d.verdict === "skip") return `Skip — ${d.reason || "not worth encoding"}`;
    if (d.verdict === "music") return `Music — re-encoded with the Music settings`;
    return `Can't say yet — ${d.reason || "check.py gave no answer"}`;
  }

  function render(d) {
    const facts = [["File", d.name], ["Kind", d.kind || "–"], ["Size", gb(d.size_bytes)], ["Length", dur(d.duration_seconds)]];
    let html = `<section class="card"><p class="pf-verdict">${esc(verdictText(d))}</p>
      <dl class="pf-facts">${facts.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(String(v))}</dd></div>`).join("")}</dl>`;
    if (d.targets) {
      html += `<p>Encode at <b>CQ ${d.targets.cq}</b>, capped at <b>${(d.targets.maxrate_kbps / 1000).toFixed(1)} Mb/s</b> (${d.av1_allowed ? "HEVC, or AV1 on a GPU that can encode it" : "HEVC"}). `
        + `The result must be at least <b>${d.targets.min_saving}% smaller</b>, or the original is kept.</p>`;
    }
    if (d.quality_check) {
      html += `<p>Quality check: a ${d.quality_check.seconds}s sample must score SSIM ≥ ${d.quality_check.min_ssim} or VMAF ≥ ${d.quality_check.min_vmaf} (${d.quality_check.on_low === "keep_original" ? "the original is kept if it scores low" : "low scores are flagged"}).</p>`;
    }
    if (d.verdict === "music" && d.music) {
      const t = d.music.target;
      if (t) html += `<p>Target: <b>${esc(t.format)}</b> at ${esc(t.bitrate)} (must be at least ${t.min_saving}% smaller).</p>`;
      if (d.music.source_audio.length) html += `<p>Source audio:</p><ul class="pf-list">${d.music.source_audio.map(a => `<li>${esc(a.codec)} · ${a.channels} channel${a.channels === 1 ? "" : "s"}${a.sample_rate ? ` · ${esc(String(a.sample_rate))} Hz` : ""}</li>`).join("")}</ul>`;
    }
    if (d.plan) {
      const v = d.plan.video;
      if (v) html += `<p>Video: ${esc(v.codec || "unknown")} ${v.width}×${v.height} ${esc(v.hdr || "")} — kept at the same resolution.</p>`;
      const audio = d.plan.audio;
      html += `<p>Audio kept (${audio.kept.length}):</p><ul class="pf-list">${audio.kept.map(audioLine).join("") || "<li class='muted'>none</li>"}</ul>`;
      if (audio.dropped) html += `<p class="muted small">${audio.dropped} audio track${audio.dropped === 1 ? "" : "s"} would be dropped.</p>`;
      if (audio.extra_stereo) html += `<p>Plus a stereo track: ${esc(audio.extra_stereo.to || "")} ${esc(audio.extra_stereo.bitrate || "")}.</p>`;
      const subs = d.plan.subtitles;
      html += `<p>Subtitles kept (${subs.kept.length}):</p><ul class="pf-list">${subs.kept.map(s => `<li>${esc(s.language)} · ${esc(s.codec)}</li>`).join("") || "<li class='muted'>none</li>"}</ul>`;
      if (subs.dropped) html += `<p class="muted small">${subs.dropped} subtitle track${subs.dropped === 1 ? "" : "s"} would be dropped.</p>`;
    }
    html += `<p class="muted small">Preview only — nothing is encoded, queued or changed. The worker re-checks with the same rules when it picks the file up.</p></section>`;
    $("pfResult").innerHTML = html;
  }

  async function preview() {
    const path = $("pfPath").value.trim();
    if (!path) { $("pfStatus").textContent = "Pick a queued file, or type a file path first."; return; }
    $("pfStatus").textContent = "Probing… (a few seconds)";
    try {
      render(await api("/api/preflight?path=" + encodeURIComponent(path)));
      $("pfStatus").textContent = "";
    } catch (e) {
      $("pfResult").innerHTML = `<section class="card"><p class="err">${esc(e.message)}</p></section>`;
      $("pfStatus").textContent = "";
    }
  }

  $("pfGo").onclick = preview;
  $("pfPath").addEventListener("keydown", e => { if (e.key === "Enter") preview(); });
  $("pfQueue").onchange = e => { $("pfPath").value = e.target.value; };
  macenc.tab("preflight", { open: loadQueue });
})();
