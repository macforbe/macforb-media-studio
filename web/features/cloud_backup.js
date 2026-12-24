/* Cloud backup buttons (features/cloud_backup.py): Connect, Upload now, Disconnect,
   plus the connection / last-upload line, under the Settings -> General card.
   The card is drawn by app.js from the feature's fields, so this script waits
   for it (MutationObserver) and adds one row; ids start with "cbk" so they
   stay unique on the page. */
(function () {
  var configured = false;   // last known from /api/cloud-backup: client id, secret and redirect URI in place
  function refreshStatus(box) {
    api("/api/cloud-backup").then(function (d) {
      configured = !!d.configured;
      box.textContent = d.needs_reauth
        ? "Google refused the saved sign-in (it may have been revoked). Click Connect Google Drive to sign in again."
        : d.connected
          ? "Connected to " + (d.providers.find(function (p) { return p.id === d.provider; }) || {}).title
            + (d.last ? " · last upload: " + new Date(d.last * 1000).toLocaleString() : " · nothing uploaded yet")
          : !d.configured
          ? "One-time setup needed (about 2 minutes): follow the steps below, paste in the Client ID, Client secret and Redirect URI, click Save, then Connect."
          : "Not connected yet. Click Connect Google Drive — you will be taken to Google to sign in, then brought back here.";
      var setupBox = document.getElementById("cbkSetup");
      if (setupBox) {
        var showSetup = !d.connected && !d.configured && d.setup;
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
      var filesBox = document.getElementById("cbkFiles");
      if (filesBox) {
        var showFiles = d.connected && !d.needs_reauth;
        filesBox.classList.toggle("hidden", !showFiles);
        if (showFiles) loadCloudFiles();
      }
    }).catch(function (e) { box.textContent = e.message; });
  }

  // List the backups in the cloud (1.64.0). Downloading one puts it in the local backup folder,
  // where the Backups list's Verify / Restore takes over -- this never restores on its own.
  function loadCloudFiles() {
    var box = document.getElementById("cbkFiles");
    if (!box) return;
    api("/api/cloud-backup/files").then(function (d) {
      box.textContent = "";
      if (!d.files.length) { box.textContent = "No cloud backups yet."; return; }
      var heading = document.createElement("b"); heading.textContent = "Cloud backups"; box.appendChild(heading);
      var help = document.createElement("div"); help.className = "help";
      help.textContent = "Download one into the local backup folder, then Verify and Restore it from the Backups list.";
      box.appendChild(help);
      d.files.forEach(function (file) {
        var row = document.createElement("div");
        row.className = "row gap-s";
        row.style.cssText = "flex-wrap:wrap;align-items:center";
        var label = document.createElement("span");
        var when = file.created_at ? new Date(file.created_at).toLocaleString() : "";
        label.textContent = file.name + (file.size ? " · " + (file.size / 1e6).toFixed(1) + " MB" : "") + (when ? " · " + when : "");
        var button = document.createElement("button");
        button.type = "button"; button.textContent = "Download"; button.dataset.cbkFile = file.id;
        button.addEventListener("click", function () {
          button.disabled = true;
          api("/api/cloud-backup/download", { file_id: file.id }).then(function (r) { toast(r.message); loadCloudFiles(); })
            .catch(function (e) { toast(e.message); }).finally(function () { button.disabled = false; });
        });
        row.append(label, button);
        box.appendChild(row);
      });
    }).catch(function (e) { box.textContent = "Couldn't list the cloud backups: " + e.message; });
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
    var filesBox = document.createElement("div");
    filesBox.id = "cbkFiles";
    filesBox.className = "help hidden";
    filesBox.style.flex = "1 1 100%";
    row.append(status, setupBox, connect, upload, disconnect, filesBox);
    card.appendChild(row);
    refreshStatus(status);
    connect.addEventListener("click", function () {
      if (!configured) {
        toast("Paste in your Client ID, Client secret and Redirect URI above, click Save, then Connect again.");
        setupBox.classList.remove("hidden");
        setupBox.scrollIntoView({behavior: "smooth", block: "center"});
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
