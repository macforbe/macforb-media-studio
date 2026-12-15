// Quiet hours (features/gpu_schedule.py): show a tick box per GPU instead of the "Which GPUs" text box.
// The text box stays (hidden) and holds the ticked GPUs' ids, so the normal Save button saves them.
(() => {
  let gpuNames = null;
  async function drawTickBoxes() {
    const box = $("ff-gpu_schedule-gpus"); if (!box) return;
    if (!gpuNames) gpuNames = (await api("/api/gpu-schedule").catch(() => ({workers: {}}))).workers;
    box.style.display = "none";
    let holder = $("gpuScheduleTicks");
    if (!holder) {
      holder = document.createElement("div"); holder.id = "gpuScheduleTicks"; holder.className = "row";
      box.after(holder);
      holder.addEventListener("change", () => {
        box.value = [...holder.querySelectorAll("input:checked")].map(tick => tick.value).join(",");
      });
    }
    const chosen = new Set(box.value.split(",").filter(Boolean));
    holder.innerHTML = Object.entries(gpuNames).map(([id, label]) =>
      `<label class="check"><input type="checkbox" value="${esc(id)}" ${chosen.has(id) ? "checked" : ""}> ${esc(label)}</label>`).join("")
      || `<span class="muted small">No GPUs set up yet (Settings → GPUs &amp; machines).</span>`;
  }
  const fillBefore = fillFeatureSettings;
  fillFeatureSettings = function (s) { fillBefore(s); drawTickBoxes(); };
  if (settings) drawTickBoxes();
})();
