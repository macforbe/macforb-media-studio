/* Cloud backup buttons (features/cloud_backup.py): Connect, Upload now, Disconnect,
   plus the connection / last-upload line, under the Settings -> General card.
   The card is drawn by app.js from the feature's fields, so this script waits
   for it (MutationObserver) and adds one row; ids start with "cbk" so they
   stay unique on the page. */
(function () {
  var configured = false;   // last known from /api/cloud-backup: client id, secret and redirect URI in place
  var builtin = false;      // a built-in client ID is set: sign in only, no fields to fill
  function refreshStatus(box) {
    api("/api/cloud-backup").then(function (d) {
      configured = !!d.configured;
      builtin = !!d.builtin;
      box.textContent = d.needs_reauth
        ? "Google refused the saved sign-in (it may have been revoked). Click Connect Google Drive to sign in again."
        : d.connected
          ? "Connected to " + (d.providers.find(function (p) { return p.id === d.provider; }) || {}).title
            + (d.last ? " · last upload: " + new Date(d.last * 1000).toLocaleString() : " · nothing uploaded yet")
          : d.builtin && !d.configured
          ? "Built-in Google client is set, but its secret is missing on the server (MACENC_GOOGLE_CLIENT_SECRET)."
          : !d.configured
          ? "One-time setup needed (about 2 minutes): follow the steps below, paste in the Client ID, Client secret and Redirect URI, click Save, then Connect."
          : "Not connected yet. Click Connect Google Drive — you will be taken to Google to sign in, then brought back here.";
      var setupBox = document.getElementById("cbkSetup");
      if (setupBox) {
        var showSetup = !d.connected && !d.configured && !d.builtin && d.setup;
        setupBox.classList.toggle("hidden", !showSetup);
        if (showSetup) {
          setupBox.innerHTML = "";
          var link = document.createElement("a");
          link.href = d.setup.url; link.target = "_blank"; link.rel = "noopener";
          link.textContent = "Open Google Cloud Console → Credentials";
          setupBox.appendChild(link);
          var list = document.createElement("ol");
          (d.setup.steps || []).forEach(function (step) {
            var item = document.createElement("li"); item.textContent = step; list.appendChild(item);
          });
          setupBox.appendChild(list);
        }
      }
      var connect = document.getElementById("cbkConnect");
      if (connect) connect.classList.toggle("hidden", d.connected && !d.needs_reauth);   // always shown until connected
      var disconnect = document.getElementById("cbkDisconnect");
      if (disconnect) disconnect.classList.toggle("hidden", !d.connected);
      var upload = document.getElementById("cbkUpload");
      if (upload) upload.classList.toggle("hidden", !d.connected || d.needs_reauth || !d.enabled);
    }).catch(function (e) { box.textContent = e.message; });
  }

  function addRow(card) {
    if (card.dataset.cbkReady) return;
    card.dataset.cbkReady = "1";
    var row = document.createElement("div");
    row.className = "row gap-s";
    row.style.cssText = "flex-wrap:wrap;align-items:center;margin-top:10px";
    var status = document.createElement("div");
    status.id = "cbkStatus";
    status.className = "help";
    status.style.flex = "1 1 100%";
    var setupBox = document.createElement("div");
    setupBox.id = "cbkSetup";
    setupBox.className = "help hidden";
    setupBox.style.flex = "1 1 100%";
    var connect = document.createElement("button");
    connect.id = "cbkConnect";
    connect.type = "button";
    connect.className = "primary";
    connect.textContent = "Connect Google Drive ↗";
    var upload = document.createElement("button");
    upload.id = "cbkUpload";
    upload.type = "button";
    upload.textContent = "Upload now";
    var disconnect = document.createElement("button");
    disconnect.id = "cbkDisconnect";
    disconnect.type = "button";
    disconnect.textContent = "Disconnect";
    row.append(status, setupBox, connect, upload, disconnect);
    card.appendChild(row);
    refreshStatus(status);
    connect.addEventListener("click", function () {
      if (!configured) {
        if (builtin) {
          toast("The built-in client's secret is missing on the server (MACENC_GOOGLE_CLIENT_SECRET).");
        } else {
          toast("Paste in the Client ID, Client secret and Redirect URI above, click Save, then Connect again.");
          setupBox.classList.remove("hidden");
          setupBox.scrollIntoView({behavior: "smooth", block: "center"});
        }
        return;
      }
      window.location.href = "/api/cloud-backup/connect";   // Google sign-in, then back here
    });
    upload.addEventListener("click", function () {
      upload.disabled = true;
      api("/api/cloud-backup/upload", {}).then(function (r) { toast(r.message); refreshStatus(status); })
        .catch(function (e) { toast(e.message); }).finally(function () { upload.disabled = false; });
    });
    disconnect.addEventListener("click", function () {
      if (!confirm("Disconnect? The saved cloud backup login is forgotten and uploads stop until you connect again.")) return;
      api("/api/cloud-backup/disconnect", {}).then(function (r) { toast(r.message); refreshStatus(status); })
        .catch(function (e) { toast(e.message); });
    });
  }

  new MutationObserver(function () {
    var card = document.querySelector('[data-feature-card="cloud_backup"]');
    if (card) addRow(card);
  }).observe(document.body, { childList: true, subtree: true });
})();
