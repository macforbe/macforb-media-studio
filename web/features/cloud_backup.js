/* Cloud backup buttons (features/cloud_backup.py): Connect, Upload now, Disconnect,
   plus the connection / last-upload line, under the Settings -> General card.
   The card is drawn by app.js from the feature's fields, so this script waits
   for it (MutationObserver) and adds one row; ids start with "cbk" so they
   stay unique on the page. */
(function () {
  function refreshStatus(box) {
    api("/api/cloud-backup").then(function (d) {
      box.textContent = d.connected
        ? "Connected to " + (d.providers.find(function (p) { return p.id === d.provider; }) || {}).title
          + (d.last ? " · last upload: " + new Date(d.last * 1000).toLocaleString() : " · nothing uploaded yet")
        : "Not connected yet. Save the client ID, secret and redirect URI above, then Connect.";
      var connect = document.getElementById("cbkConnect");
      if (connect) connect.classList.toggle("hidden", d.connected);
      var disconnect = document.getElementById("cbkDisconnect");
      if (disconnect) disconnect.classList.toggle("hidden", !d.connected);
      var upload = document.getElementById("cbkUpload");
      if (upload) upload.classList.toggle("hidden", !d.connected || !d.enabled);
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
    var connect = document.createElement("a");
    connect.id = "cbkConnect";
    connect.className = "primary";
    connect.href = "/api/cloud-backup/connect";
    connect.textContent = "Connect Google Drive";
    var upload = document.createElement("button");
    upload.id = "cbkUpload";
    upload.type = "button";
    upload.textContent = "Upload now";
    var disconnect = document.createElement("button");
    disconnect.id = "cbkDisconnect";
    disconnect.type = "button";
    disconnect.textContent = "Disconnect";
    row.append(status, connect, upload, disconnect);
    card.appendChild(row);
    refreshStatus(status);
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
