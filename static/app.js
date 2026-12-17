(() => {
  const $ = (id) => document.getElementById(id);
  const CHUNK_SIZE = 1024 * 1024; // 1 MB raw binary chunks (zero RAM bloat)

  const state = {
    role: "sender",
    senderCode: null,
    senderSSE: null,
    queuedFiles: [],
    sending: false,
    receiverCode: null,
    receiverId: null,
    receiverSSE: null,
    urls: [],
  };

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let idx = 0;
    let val = bytes;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx++;
    }
    return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
  }

  function switchTab(role) {
    state.role = role;
    $("senderTab").classList.toggle("active", role === "sender");
    $("receiverTab").classList.toggle("active", role === "receiver");
    $("senderPanel").classList.toggle("active", role === "sender");
    $("receiverPanel").classList.toggle("active", role === "receiver");
  }

  $("senderTab").addEventListener("click", () => switchTab("sender"));
  $("receiverTab").addEventListener("click", () => switchTab("receiver"));

  async function loadServerInfo() {
    try {
      const res = await fetch("/api/info");
      const info = await res.json();
      state.urls = info.urls || [window.location.origin];
      const select = $("urlSelect");
      select.innerHTML = "";
      for (const u of state.urls) {
        const opt = document.createElement("option");
        opt.value = u;
        opt.textContent = u;
        select.appendChild(opt);
      }
    } catch {
      state.urls = [window.location.origin];
    }
  }

  function updateQR() {
    if (!state.senderCode) return;
    const base = $("urlSelect").value || window.location.origin;
    const fullUrl = `${base}/?code=${state.senderCode}`;
    $("qrImage").src = `/api/qr?text=${encodeURIComponent(fullUrl)}`;
  }

  $("urlSelect").addEventListener("change", updateQR);
  $("copyUrlBtn").addEventListener("click", async () => {
    const base = $("urlSelect").value || window.location.origin;
    const text = `${base}/?code=${state.senderCode || ""}`;
    try {
      await navigator.clipboard.writeText(text);
      $("senderStatus").textContent = "تم نسخ الرابط بنجاح.";
    } catch {
      $("senderStatus").textContent = `انسخ هذا الرابط يدوياً: ${text}`;
    }
  });

  function renderReceivers(receivers) {
    const container = $("receiversList");
    container.innerHTML = "";
    if (!receivers || receivers.length === 0) {
      const span = document.createElement("span");
      span.className = "chip waiting";
      span.textContent = "بانتظار دخول جهاز مستقبِل...";
      container.appendChild(span);
      return;
    }
    for (const r of receivers) {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = `● ${r.name}`;
      container.appendChild(chip);
    }
  }

  function renderFileCard(file, code, isSender = false) {
    const card = document.createElement("div");
    card.className = "file-card";
    card.dataset.fileId = file.id;

    if (file.isImage) {
      const img = document.createElement("img");
      img.className = "file-thumb";
      img.loading = "lazy";
      img.alt = file.name;
      img.src = `/api/rooms/${code}/files/${file.id}?inline=1`;
      card.appendChild(img);
    }

    const body = document.createElement("div");
    body.className = "file-body";

    const name = document.createElement("div");
    name.className = "file-name";
    name.textContent = file.name;
    body.appendChild(name);

    const meta = document.createElement("div");
    meta.className = "file-meta";
    meta.textContent = `${formatBytes(file.size)} • ${file.mime}`;
    body.appendChild(meta);

    if (file.sha256) {
      const hash = document.createElement("div");
      hash.className = "hash-badge";
      hash.textContent = `✓ SHA-256: ${file.sha256.slice(0, 12)}...`;
      body.appendChild(hash);
    }

    const link = document.createElement("a");
    link.className = "download-btn";
    link.href = `/api/rooms/${code}/files/${file.id}`;
    link.download = file.name;
    link.textContent = isSender ? "معاينة / تنزيل نسخة" : "تنزيل الملف";
    body.appendChild(link);

    card.appendChild(body);
    return card;
  }

  function addFileToGrid(gridId, wrapId, file, code, isSender) {
    const grid = $(gridId);
    if (grid.querySelector(`[data-file-id="${file.id}"]`)) return;
    $(wrapId).classList.remove("hidden");
    grid.prepend(renderFileCard(file, code, isSender));
  }

  // ---- SENDER FLOW ----
  $("createRoomBtn").addEventListener("click", async () => {
    $("createRoomBtn").disabled = true;
    try {
      const res = await fetch("/api/rooms", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "فشل إنشاء الغرفة");

      state.senderCode = data.code;
      $("roomCodeDisplay").textContent = data.code;
      $("createBox").classList.add("hidden");
      $("roomActiveBox").classList.remove("hidden");
      $("closeRoomBtn").classList.remove("hidden");
      $("senderStatus").textContent = "نقطة الاتصال جاهزة! أعطِ الرمز للمستقبِل أو امسح كود QR.";
      renderReceivers(data.receivers);
      updateQR();

      if (state.senderSSE) state.senderSSE.close();
      const es = new EventSource(`/api/rooms/${data.code}/events`);
      state.senderSSE = es;

      es.addEventListener("snapshot", (e) => {
        const snap = JSON.parse(e.data);
        renderReceivers(snap.receivers);
      });
      es.addEventListener("receivers_updated", (e) => {
        const d = JSON.parse(e.data);
        renderReceivers(d.receivers);
        if (d.receivers.length > 0) {
          $("senderStatus").textContent = `متصل الآن مع ${d.receivers.length} جهاز — يمكنك إرسال الصور والملفات فوراً.`;
        }
      });
      es.addEventListener("room_closed", () => {
        resetSenderUI("تم إغلاق نقطة الاتصال ومسح الملفات المؤقتة.");
      });
    } catch (err) {
      $("senderStatus").textContent = `خطأ: ${err.message}`;
    } finally {
      $("createRoomBtn").disabled = false;
    }
  });

  function resetSenderUI(msg) {
    if (state.senderSSE) {
      state.senderSSE.close();
      state.senderSSE = null;
    }
    state.senderCode = null;
    state.queuedFiles = [];
    $("createBox").classList.remove("hidden");
    $("roomActiveBox").classList.add("hidden");
    $("closeRoomBtn").classList.add("hidden");
    $("sentFilesList").innerHTML = "";
    $("sentHistoryWrap").classList.add("hidden");
    $("selectedQueue").innerHTML = "";
    $("selectedQueue").classList.add("hidden");
    $("sendBtn").classList.add("hidden");
    $("sendProgressWrap").classList.add("hidden");
    $("senderStatus").textContent = msg;
  }

  $("closeRoomBtn").addEventListener("click", async () => {
    if (!state.senderCode) return;
    const code = state.senderCode;
    await fetch(`/api/rooms/${code}/close`, { method: "POST" }).catch(() => {});
    resetSenderUI("تم إغلاق النقطة ومسح جميع الملفات المؤقتة.");
  });

  function handleSelectedFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    state.queuedFiles.push(...files);
    renderQueue();
  }

  function renderQueue() {
    const box = $("selectedQueue");
    box.innerHTML = "";
    if (!state.queuedFiles.length) {
      box.classList.add("hidden");
      $("sendBtn").classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    $("sendBtn").classList.remove("hidden");
    state.queuedFiles.forEach((f, idx) => {
      const row = document.createElement("div");
      row.className = "queue-item";
      const info = document.createElement("span");
      info.textContent = `${f.name} (${formatBytes(f.size)})`;
      const rm = document.createElement("button");
      rm.className = "btn-ghost";
      rm.type = "button";
      rm.textContent = "إزالة";
      rm.onclick = () => {
        state.queuedFiles.splice(idx, 1);
        renderQueue();
      };
      row.appendChild(info);
      row.appendChild(rm);
      box.appendChild(row);
    });
  }

  const dropzone = $("dropzone");
  $("pickFilesBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    $("fileInput").click();
  });
  dropzone.addEventListener("click", () => $("fileInput").click());
  $("fileInput").addEventListener("change", (e) => {
    handleSelectedFiles(e.target.files);
    e.target.value = "";
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    handleSelectedFiles(e.dataTransfer.files);
  });

  $("sendBtn").addEventListener("click", async () => {
    if (!state.senderCode || !state.queuedFiles.length || state.sending) return;
    state.sending = true;
    $("sendBtn").disabled = true;
    $("sendProgressWrap").classList.remove("hidden");

    const filesToSend = [...state.queuedFiles];
    state.queuedFiles = [];
    renderQueue();

    try {
      for (let i = 0; i < filesToSend.length; i++) {
        const file = filesToSend[i];
        const startedAt = performance.now();
        $("sendProgressLabel").textContent = `إرسال (${i + 1}/${filesToSend.length}): ${file.name}`;
        $("sendProgressFill").style.width = "0%";
        $("sendSpeedLabel").textContent = "";

        const initRes = await fetch(`/api/rooms/${state.senderCode}/upload/init`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name: file.name,
            size: file.size,
            mime: file.type || "application/octet-stream",
          }),
        });
        const initData = await initRes.json();
        if (!initRes.ok) throw new Error(initData.error || "فشل بدء الرفع");

        const fileId = initData.fileId;
        let offset = 0;
        while (offset < file.size || (file.size === 0 && offset === 0)) {
          const end = Math.min(offset + CHUNK_SIZE, file.size);
          const slice = file.slice(offset, end);
          const chunkRes = await fetch(`/api/rooms/${state.senderCode}/upload/${fileId}/chunk`, {
            method: "POST",
            headers: { "Content-Type": "application/octet-stream" },
            body: slice,
          });
          if (!chunkRes.ok) throw new Error("انقطع الاتصال أثناء رفع الدفعة");

          offset = end;
          const pct = file.size > 0 ? Math.round((offset / file.size) * 100) : 100;
          const elapsed = Math.max((performance.now() - startedAt) / 1000, 0.05);
          const speed = offset / elapsed;
          $("sendProgressFill").style.width = `${pct}%`;
          $("sendSpeedLabel").textContent = `${pct}% • ${formatBytes(speed)}/s`;
          if (file.size === 0) break;
        }

        const finRes = await fetch(`/api/rooms/${state.senderCode}/upload/${fileId}/finish`, {
          method: "POST",
        });
        const meta = await finRes.json();
        if (!finRes.ok) throw new Error(meta.error || "فشل إنهاء الإرسال");

        addFileToGrid("sentFilesList", "sentHistoryWrap", meta, state.senderCode, true);
      }
      $("senderStatus").textContent = `تم إرسال ${filesToSend.length} ملف بنجاح مع التحقق ببصمة SHA-256!`;
    } catch (err) {
      $("senderStatus").textContent = `فشل الإرسال: ${err.message}`;
    } finally {
      state.sending = false;
      $("sendBtn").disabled = false;
    }
  });

  // ---- RECEIVER FLOW ----
  async function joinRoom(code) {
    const clean = (code || "").trim();
    if (!/^\d{6}$/.test(clean)) {
      $("receiverStatus").textContent = "أدخل رمزاً صحيحاً مكوّناً من 6 أرقام.";
      return;
    }
    $("joinRoomBtn").disabled = true;
    $("receiverStatus").textContent = "جاري الربط بنقطة الاتصال...";

    try {
      const name = $("deviceNameInput").value.trim() || "جهاز مستقبِل";
      const res = await fetch(`/api/rooms/${clean}/join`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "تعذر الاتصال بالرمز");

      state.receiverCode = clean;
      state.receiverId = data.receiverId;
      $("joinBox").classList.add("hidden");
      $("leaveRoomBtn").classList.remove("hidden");
      $("receiverStatus").textContent = `تم الربط بنقطة الاتصال (${clean}) بنجاح! بانتظار الملفات...`;

      for (const f of data.files || []) {
        addFileToGrid("receivedFilesList", "receivedFilesWrap", f, clean, false);
      }

      if (state.receiverSSE) state.receiverSSE.close();
      const es = new EventSource(`/api/rooms/${clean}/events?rid=${encodeURIComponent(data.receiverId)}`);
      state.receiverSSE = es;

      es.addEventListener("upload_started", (e) => {
        const d = JSON.parse(e.data);
        $("receiveProgressWrap").classList.remove("hidden");
        $("receiveProgressLabel").textContent = `المرسِل يرسل الآن: ${d.name} (${formatBytes(d.size)})`;
        $("receivePercentLabel").textContent = "0%";
        $("receiveProgressFill").style.width = "0%";
      });

      es.addEventListener("upload_progress", (e) => {
        const d = JSON.parse(e.data);
        const pct = d.size > 0 ? Math.round((d.received / d.size) * 100) : 100;
        $("receivePercentLabel").textContent = `${pct}%`;
        $("receiveProgressFill").style.width = `${pct}%`;
      });

      es.addEventListener("file_ready", (e) => {
        const file = JSON.parse(e.data);
        $("receiveProgressWrap").classList.add("hidden");
        $("receiverStatus").textContent = `وصل ملف جديد: ${file.name} (${formatBytes(file.size)}) — جاهز للتنزيل!`;
        addFileToGrid("receivedFilesList", "receivedFilesWrap", file, clean, false);
      });

      es.addEventListener("room_closed", () => {
        leaveRoom("أغلق المرسِل نقطة الاتصال.");
      });
    } catch (err) {
      $("receiverStatus").textContent = `خطأ: ${err.message}`;
    } finally {
      $("joinRoomBtn").disabled = false;
    }
  }

  function leaveRoom(msg) {
    if (state.receiverSSE) {
      state.receiverSSE.close();
      state.receiverSSE = null;
    }
    state.receiverCode = null;
    state.receiverId = null;
    $("joinBox").classList.remove("hidden");
    $("leaveRoomBtn").classList.add("hidden");
    $("receiveProgressWrap").classList.add("hidden");
    $("receiverStatus").textContent = msg;
  }

  $("joinRoomBtn").addEventListener("click", () => joinRoom($("joinCodeInput").value));
  $("joinCodeInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") joinRoom($("joinCodeInput").value);
  });
  $("leaveRoomBtn").addEventListener("click", () => leaveRoom("تم قطع الاتصال."));

  // Auto-join if opened via QR (?code=123456)
  (async () => {
    await loadServerInfo();
    const params = new URLSearchParams(window.location.search);
    const autoCode = params.get("code");
    if (autoCode && /^\d{6}$/.test(autoCode)) {
      switchTab("receiver");
      $("joinCodeInput").value = autoCode;
      joinRoom(autoCode);
    }
  })();
})();
