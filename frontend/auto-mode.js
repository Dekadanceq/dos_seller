const autoQueueInput = document.querySelector("#auto-queue-input");
const autoDesignBriefInput = document.querySelector("#auto-design-brief-input");
const autoDiscoveryCategory = document.querySelector("#auto-discovery-category");
const autoDiscoveryLimit = document.querySelector("#auto-discovery-limit");
const autoDiscoveryButton = document.querySelector("#auto-discovery-button");
const autoDiscoverySummary = document.querySelector("#auto-discovery-summary");
const autoQueueStartButton = document.querySelector("#auto-queue-start-button");
const autoQueueRefreshButton = document.querySelector("#auto-queue-refresh-button");
const autoQueueStatus = document.querySelector("#auto-queue-status");
const autoQueueSummary = document.querySelector("#auto-queue-summary");
const autoQueueResults = document.querySelector("#auto-queue-results");

const AUTO_QUEUE_JOB_STORAGE_KEY = "wb-auto-queue-job-id";
const AUTO_QUEUE_POLL_MS = 4000;

const autoState = {
  job: null,
  pollTimer: null,
};

function autoSetStatus(message, kind = "muted") {
  autoQueueStatus.textContent = message;
  autoQueueStatus.className = `status-box ${kind}`;
}

function autoSetDiscoverySummary(message, kind = "muted") {
  autoDiscoverySummary.textContent = message;
  autoDiscoverySummary.className = `status-box ${kind}`;
}

function autoPostJson(path, payload) {
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  }).then(async (response) => {
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.message || "Запрос завершился ошибкой.");
    }
    return data;
  });
}

function parseAutoQueueUrls() {
  return autoQueueInput.value
    .split(/\r?\n/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function isAutoQueueFinished(job) {
  return ["completed", "completed_with_errors", "failed", "interrupted"].includes(job?.status || "");
}

function rememberAutoJob(jobId) {
  if (!jobId) {
    localStorage.removeItem(AUTO_QUEUE_JOB_STORAGE_KEY);
    return;
  }
  localStorage.setItem(AUTO_QUEUE_JOB_STORAGE_KEY, jobId);
}

function stopAutoPolling() {
  if (!autoState.pollTimer) {
    return;
  }
  clearTimeout(autoState.pollTimer);
  autoState.pollTimer = null;
}

function scheduleAutoPolling() {
  stopAutoPolling();
  if (!autoState.job || isAutoQueueFinished(autoState.job)) {
    return;
  }
  autoState.pollTimer = setTimeout(() => {
    refreshAutoQueueStatus(false);
  }, AUTO_QUEUE_POLL_MS);
}

function renderAutoQueueItems(items) {
  autoQueueResults.replaceChildren();
  if (!items.length) {
    const empty = document.createElement("div");
    empty.className = "empty-box";
    empty.textContent = "Очередь пока пустая.";
    autoQueueResults.append(empty);
    return;
  }

  items.forEach((item) => {
    const card = document.createElement("article");
    card.className = `auto-item-card ${item.status || "queued"}`;

    const head = document.createElement("div");
    head.className = "auto-item-head";

    const title = document.createElement("strong");
    title.textContent = `#${item.index} ${item.vendorCode || item.url}`;
    head.append(title);

    const badge = document.createElement("span");
    badge.className = `badge ${
      item.status === "failed" || item.status === "interrupted"
        ? "blocked"
        : item.status === "running"
        ? "active"
        : item.status === "queued"
        ? "idle"
        : "done"
    }`;
    badge.textContent = item.publishStatus || item.status || "-";
    head.append(badge);
    card.append(head);

    const url = document.createElement("p");
    url.className = "minor-copy auto-item-url";
    url.textContent = item.url || "-";
    card.append(url);

    const meta = document.createElement("div");
    meta.className = "meta-grid compact";
    meta.innerHTML = [
      `<p><strong>Стадия:</strong> ${item.stage || "-"}</p>`,
      `<p><strong>Источник:</strong> ${item.sourceNmId || "-"}</p>`,
      `<p><strong>WB nmId:</strong> ${item.publishedNmId || "-"}</p>`,
      `<p><strong>Текст:</strong> ${item.textStatus || "-"}</p>`,
      `<p><strong>Фото:</strong> ${item.imageStatus || "-"}</p>`,
      `<p><strong>AI/fallback:</strong> ${item.generatedMediaCount || 0}/${item.fallbackMediaCount || 0}</p>`,
    ].join("");
    card.append(meta);

    const message = document.createElement("div");
    message.className = `status-box ${
      item.status === "failed" || item.status === "interrupted"
        ? "error"
        : item.status === "published" || item.status === "updated"
        ? "success"
        : "muted"
    }`;
    message.textContent = item.message || "-";
    card.append(message);

    if ((item.errors || []).length) {
      const errors = document.createElement("ul");
      errors.className = "clean-list";
      (item.errors || []).forEach((entry) => {
        const li = document.createElement("li");
        li.textContent = entry;
        errors.append(li);
      });
      card.append(errors);
    }

    autoQueueResults.append(card);
  });
}

function renderAutoQueue(job) {
  if (!job) {
    autoQueueSummary.textContent = "Очередь еще не запускалась.";
    autoQueueSummary.className = "status-box muted";
    renderAutoQueueItems([]);
    return;
  }

  const summaryText = [
    `Job: ${job.jobId}`,
    `Статус: ${job.status}`,
    `Готово: ${job.completedCount || 0}/${job.totalCount || 0}`,
    `Успешно: ${job.successCount || 0}`,
    `С ошибками: ${job.failedCount || 0}`,
    `Цена: ${job.fixedPrice || 5000}`,
  ].join(" | ");

  autoQueueSummary.textContent = summaryText;
  autoQueueSummary.className = `status-box ${
    job.status === "completed"
      ? "success"
      : job.status === "completed_with_errors" || job.status === "failed"
      ? "error"
      : "muted"
  }`;

  renderAutoQueueItems(Array.isArray(job.items) ? job.items : []);
  const discovery = job.discovery || null;
  if (discovery) {
    autoSetDiscoverySummary(
      `Подобрано ${discovery.count || 0} generic-кандидатов. Категория: ${discovery.category}. Повторов отфильтровано: ${discovery.skippedKnownCount || 0}.`,
      "success",
    );
  }
}

function applyAutoJob(job) {
  autoState.job = job;
  rememberAutoJob(job?.jobId || "");
  renderAutoQueue(job);
  if (!job) {
    autoSetStatus("Очередь еще не запускалась.", "muted");
    stopAutoPolling();
    return;
  }
  const kind =
    job.status === "completed"
      ? "success"
      : job.status === "completed_with_errors" || job.status === "failed" || job.status === "interrupted"
      ? "error"
      : "muted";
  autoSetStatus(
    isAutoQueueFinished(job)
      ? "Очередь завершила обработку. Ниже показан итог по каждой ссылке."
      : job.status === "interrupted"
      ? "Очередь была сохранена после перезапуска сервера. Ниже доступно последнее состояние."
      : "Очередь работает. Статус будет обновляться автоматически.",
    kind,
  );
  scheduleAutoPolling();
}

async function startAutoQueue() {
  const urls = parseAutoQueueUrls();
  if (!urls.length) {
    autoSetStatus("Добавьте хотя бы одну ссылку WB.", "error");
    return;
  }

  autoQueueStartButton.disabled = true;
  autoSetStatus("Запускаю очередь и сохраняю задания на сервере...", "muted");

  try {
    const job = await autoPostJson("/api/workflow/auto-queue/start", {
      urls,
      designBrief: autoDesignBriefInput.value.trim(),
    });
    applyAutoJob(job);
  } catch (error) {
    autoSetStatus(error.message || "Не удалось запустить очередь.", "error");
  } finally {
    autoQueueStartButton.disabled = false;
  }
}

async function discoverAutoCandidates() {
  autoDiscoveryButton.disabled = true;
  autoSetDiscoverySummary("Ищу generic-кандидатов по публичному каталогу WB...", "muted");

  try {
    const job = await autoPostJson("/api/workflow/auto-discovery/start", {
      category: autoDiscoveryCategory.value || "both",
      limit: Number(autoDiscoveryLimit.value || 10),
      designBrief: autoDesignBriefInput.value.trim(),
    });
    const discovery = job.discovery || {};
    autoQueueInput.value = Array.isArray(discovery.urls) ? discovery.urls.join("\n") : "";
    applyAutoJob(job);
    autoSetDiscoverySummary(
      `Подобрано ${discovery.count || 0} generic-кандидатов и очередь уже запущена. Повторов отфильтровано: ${discovery.skippedKnownCount || 0}.`,
      "success",
    );
  } catch (error) {
    autoSetDiscoverySummary(error.message || "Не удалось подобрать кандидатов.", "error");
  } finally {
    autoDiscoveryButton.disabled = false;
  }
}

async function refreshAutoQueueStatus(showMessage = true) {
  const jobId = autoState.job?.jobId || localStorage.getItem(AUTO_QUEUE_JOB_STORAGE_KEY) || "";
  if (!jobId) {
    if (showMessage) {
      autoSetStatus("Нет активной очереди для обновления.", "muted");
    }
    return;
  }

  autoQueueRefreshButton.disabled = true;
  try {
    const job = await autoPostJson("/api/workflow/auto-queue/status", { jobId });
    applyAutoJob(job);
  } catch (error) {
    stopAutoPolling();
    if (showMessage) {
      autoSetStatus(error.message || "Не удалось прочитать статус очереди.", "error");
    }
  } finally {
    autoQueueRefreshButton.disabled = false;
  }
}

autoDiscoveryButton.addEventListener("click", discoverAutoCandidates);
autoQueueStartButton.addEventListener("click", startAutoQueue);
autoQueueRefreshButton.addEventListener("click", () => refreshAutoQueueStatus(true));

window.addEventListener("wb:mode-change", (event) => {
  if (event.detail?.mode === "auto") {
    refreshAutoQueueStatus(false);
  }
});

renderAutoQueue(null);
autoSetDiscoverySummary("Автопоиск исключает брендовые карточки по title, brand и supplier.", "muted");
if ((window.getWbAppMode && window.getWbAppMode()) === "auto") {
  refreshAutoQueueStatus(false);
}
