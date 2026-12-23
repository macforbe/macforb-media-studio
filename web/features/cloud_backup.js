/* Cloud backup buttons (features/cloud_backup.py): Connect, Upload now, Disconnect,
   plus the connection / last-upload line, under the Settings -> General card.
   The card is drawn by app.js from the feature's fields, so this script waits
   for it (MutationObserver) and adds one row; ids start with "cbk" so they
   stay unique on the page. */
(function () {
  var pollTimer = null;
  function refreshStatus(box) {
    api("/api/cloud-backup").then(function (d) {
      box.textContent = d.connected
        ? "Connected to " + (d.providers.find(function (p) { return p.id === d.provider; }) || {}).title
          + (d.last ? " · last upload: " + new Date(d.last * 1000).toLocaleString() : " · nothing uploaded yet")
        : d.pending
          ? "Waiting: enter the code below on Google's sign-in page. macenc checks every 30 seconds."
          : !d.client_id_set
            ? "One-time setup needed (about 2 minutes): create a free client ID with the steps below, paste it in Client ID, click Save, then Connect."
            : "Not connected yet. Click Connect, then enter the code on Google's sign-in page.";
      var setupBox = document.getElementById("cbkSetup");
      if (setupBox) {
        var showSetup = !d.connected && !d.pending && !d.client_id_set && d.setup;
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
      var codeBox = document.getElementById("cbkCode");
      if (codeBox) {
        codeBox.classList.toggle("hidden", !d.pending);
        if (d.pending) {
          codeBox.innerHTML = "";
          var link = document.createElement("a");
          link.href = d.pending.verification_url || "https://google.com/device";
          link.target = "_blank"; link.rel = "noopener";
          link.textContent = "Open Google sign-in";
          var code = document.createElement("b");
          code.textContent = " " + (d.pending.user_code || "");
          codeBox.append(link, code);
        }
      }
      var connect = document.getElementById("cbkConnect");
      if (connect) connect.classList.toggle("hidden", d.connected || !!d.pending || !d.client_id_set);
      var disconnect = document.getElementById("cbkDisconnect");
      if (disconnect) disconnect.classList.toggle("hidden", !d.connected);
      var upload = document.getElementById("cbkUpload");
      if (upload) upload.classList.toggle("hidden", !d.connected || !d.enabled);
      if (!d.connected && d.pending && !pollTimer) {
        pollTimer = setInterval(function () {
          api("/api/cloud-backup").then(function (d2) {
            if (d2.connected) { clearInterval(pollTimer); pollTimer = null; refreshStatus(box); }
          }).catch(function () {});
        }, 5000);
      }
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
    var codeBox = document.createElement("div");
    codeBox.id = "cbkCode";
    codeBox.className = "help hidden";
    codeBox.style.flex = "1 1 100%";
    var setupBox = document.createElement("div");
    setupBox.id = "cbkSetup";
    setupBox.className = "help hidden";
    setupBox.style.flex = "1 1 100%";
    var connect = document.createElement("button");
    connect.id = "cbkConnect";
    connect.type = "button";
    connect.className = "primary";
    connect.textContent = "Connect Google Drive";
    var upload = document.createElement("button");
    upload.id = "cbkUpload";
    upload.type = "button";
    upload.textContent = "Upload now";
    var disconnect = document.createElement("button");
    disconnect.id = "cbkDisconnect";
    disconnect.type = "button";
    disconnect.textContent = "Disconnect";
    row.append(status, setupBox, codeBox, connect, upload, disconnect);
    card.appendChild(row);
    refreshStatus(status);
    connect.addEventListener("click", function () {
      connect.disabled = true;
      api("/api/cloud-backup/connect", {}).then(function (r) {
        toast("Enter the code shown above on Google's sign-in page.");
        refreshStatus(status);
      }).catch(function (e) { toast(e.message); }).finally(function () { connect.disabled = false; });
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
