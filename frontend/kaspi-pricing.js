const kaspiWaybillsTab = document.querySelector("#kaspi-waybills-tab");
const kaspiPricingTab = document.querySelector("#kaspi-pricing-tab");
const kaspiWaybillsPanel = document.querySelector("#kaspi-waybills-panel");
const kaspiPricingPanel = document.querySelector("#kaspi-pricing-panel");

const kaspiPricingStatus = document.querySelector("#kaspi-pricing-status");
const kaspiPricingSummary = document.querySelector("#kaspi-pricing-summary");
const kaspiPricingResults = document.querySelector("#kaspi-pricing-results");
const kaspiPricingToggleResultsButton = document.querySelector("#kaspi-pricing-toggle-results-button");
const kaspiPricingProgress = document.querySelector("#kaspi-pricing-progress");
const kaspiPricingProgressTitle = document.querySelector("#kaspi-pricing-progress-title");
const kaspiPricingProgressValue = document.querySelector("#kaspi-pricing-progress-value");
const kaspiPricingProgressBar = document.querySelector("#kaspi-pricing-progress-bar");
const kaspiPricingProgressNote = document.querySelector("#kaspi-pricing-progress-note");
const kaspiPricingFileInput = document.querySelector("#kaspi-pricing-file-input");
const kaspiPricingImportButton = document.querySelector("#kaspi-pricing-import-button");
const kaspiPricingRefreshButton = document.querySelector("#kaspi-pricing-refresh-button");
const kaspiPricingSaveButton = document.querySelector("#kaspi-pricing-save-button");
const kaspiPricingRepriceButton = document.querySelector("#kaspi-pricing-reprice-button");
const kaspiPricingBuildFeedButton = document.querySelector("#kaspi-pricing-build-feed-button");
const kaspiPricingOpenFeedButton = document.querySelector("#kaspi-pricing-open-feed-button");
const kaspiPricingAutoIntervalInput = document.querySelector("#kaspi-pricing-auto-interval-input");
const kaspiPricingAutoStartButton = document.querySelector("#kaspi-pricing-auto-start-button");
const kaspiPricingAutoStopButton = document.querySelector("#kaspi-pricing-auto-stop-button");
const kaspiPricingAutoRunNowButton = document.querySelector("#kaspi-pricing-auto-run-now-button");
const kaspiPricingAutoRefreshButton = document.querySelector("#kaspi-pricing-auto-refresh-button");
const kaspiPricingAutoStatus = document.querySelector("#kaspi-pricing-auto-status");
const kaspiPricingAutoStateValue = document.querySelector("#kaspi-pricing-auto-state-value");
const kaspiPricingAutoGroupValue = document.querySelector("#kaspi-pricing-auto-group-value");
const kaspiPricingAutoLastRunValue = document.querySelector("#kaspi-pricing-auto-last-run-value");
const kaspiPricingAutoNextRunValue = document.querySelector("#kaspi-pricing-auto-next-run-value");
const kaspiPricingAutoCheckedValue = document.querySelector("#kaspi-pricing-auto-checked-value");
const kaspiPricingAutoChangedValue = document.querySelector("#kaspi-pricing-auto-changed-value");
const kaspiPricingAutoPushedValue = document.querySelector("#kaspi-pricing-auto-pushed-value");
const kaspiPricingAutoPushFailedValue = document.querySelector("#kaspi-pricing-auto-push-failed-value");
const kaspiPricingCabinetAuthButton = document.querySelector("#kaspi-pricing-cabinet-auth-button");
const kaspiPricingCabinetRefreshButton = document.querySelector("#kaspi-pricing-cabinet-refresh-button");
const kaspiPricingCabinetOpenButton = document.querySelector("#kaspi-pricing-cabinet-open-button");
const kaspiPricingCabinetStatus = document.querySelector("#kaspi-pricing-cabinet-status");
const kaspiPricingCabinetStateValue = document.querySelector("#kaspi-pricing-cabinet-state-value");
const kaspiPricingCabinetMerchantValue = document.querySelector("#kaspi-pricing-cabinet-merchant-value");
const kaspiPricingCabinetCityValue = document.querySelector("#kaspi-pricing-cabinet-city-value");
const kaspiPricingCabinetStoreValue = document.querySelector("#kaspi-pricing-cabinet-store-value");
const kaspiPricingCabinetCheckedValue = document.querySelector("#kaspi-pricing-cabinet-checked-value");
const kaspiPricingPushLimitInput = document.querySelector("#kaspi-pricing-push-limit-input");
const kaspiPricingPushConfirmInput = document.querySelector("#kaspi-pricing-push-confirm-input");
const kaspiPricingPushPreviewButton = document.querySelector("#kaspi-pricing-push-preview-button");
const kaspiPricingPushStartButton = document.querySelector("#kaspi-pricing-push-start-button");
const kaspiPricingPushRefreshButton = document.querySelector("#kaspi-pricing-push-refresh-button");
const kaspiPricingPushStatus = document.querySelector("#kaspi-pricing-push-status");
const kaspiPricingPushResults = document.querySelector("#kaspi-pricing-push-results");
const kaspiPricingPushStateValue = document.querySelector("#kaspi-pricing-push-state-value");
const kaspiPricingPushGroupValue = document.querySelector("#kaspi-pricing-push-group-value");
const kaspiPricingPushPlannedValue = document.querySelector("#kaspi-pricing-push-planned-value");
const kaspiPricingPushSentValue = document.querySelector("#kaspi-pricing-push-sent-value");
const kaspiPricingPushFailedValue = document.querySelector("#kaspi-pricing-push-failed-value");
const kaspiPricingPushFinishedValue = document.querySelector("#kaspi-pricing-push-finished-value");
const kaspiPricingGroupFilterInput = document.querySelector("#kaspi-pricing-group-filter-input");
const kaspiPricingSearchInput = document.querySelector("#kaspi-pricing-search-input");
const kaspiPricingGroupNameInput = document.querySelector("#kaspi-pricing-group-name-input");
const kaspiPricingGroupSkusInput = document.querySelector("#kaspi-pricing-group-skus-input");
const kaspiPricingGroupApplyButton = document.querySelector("#kaspi-pricing-group-apply-button");
const kaspiPricingBulkEnabledSelect = document.querySelector("#kaspi-pricing-bulk-enabled-select");
const kaspiPricingBulkMinInput = document.querySelector("#kaspi-pricing-bulk-min-input");
const kaspiPricingBulkMaxInput = document.querySelector("#kaspi-pricing-bulk-max-input");
const kaspiPricingBulkStepInput = document.querySelector("#kaspi-pricing-bulk-step-input");
const kaspiPricingBulkApplyButton = document.querySelector("#kaspi-pricing-bulk-apply-button");
const kaspiPricingCountTotal = document.querySelector("#kaspi-pricing-count-total");
const kaspiPricingCountEnabled = document.querySelector("#kaspi-pricing-count-enabled");
const kaspiPricingCountCardUrl = document.querySelector("#kaspi-pricing-count-card-url");
const kaspiPricingCountGroups = document.querySelector("#kaspi-pricing-count-groups");
const kaspiPricingGroupsList = document.querySelector("#kaspi-pricing-groups-list");

const kaspiPricingState = {
  submode: "waybills",
  groupQuery: "",
  searchQuery: "",
  items: [],
  groups: [],
  feedUrl: "/api/kaspi/pricing/feed.xml",
  counts: {
    total: 0,
    visible: 0,
    enabled: 0,
    withCardUrl: 0,
    groups: 0,
  },
  auto: {
    enabled: false,
    status: "stopped",
    groupQuery: "",
    intervalMinutes: 5,
    lastRunAt: null,
    nextRunAt: null,
    lastCheckedCount: 0,
    lastChangedCount: 0,
    lastNewChangedCount: 0,
    lastPushedCount: 0,
    lastPushFailedCount: 0,
    lastPushSkippedCount: 0,
    lastError: "",
    runInProgress: false,
  },
  cabinet: {
    status: "idle",
    sellerUrl: "https://kaspi.kz/mc/#/products",
    startedAt: null,
    checkedAt: null,
    merchantUid: "",
    cityId: "",
    storeId: "",
    lastError: "",
    runInProgress: false,
  },
  push: {
    status: "idle",
    sellerUrl: "https://kaspi.kz/mc/#/products",
    groupQuery: "",
    searchQuery: "",
    maxItems: 200,
    startedAt: null,
    finishedAt: null,
    plannedCount: 0,
    pushedCount: 0,
    failedCount: 0,
    skippedCount: 0,
    lastError: "",
    runInProgress: false,
    feedGeneratedAt: null,
    feedUrl: "/api/kaspi/pricing/feed.xml",
    items: [],
  },
  importedAt: null,
  lastRepricedAt: null,
  showResults: false,
  expandedGroup: "",
  groupItemsLoading: false,
};
let kaspiPricingProgressTimer = null;
let kaspiPricingAutoPollTimer = null;
let kaspiPricingCabinetPollTimer = null;
let kaspiPricingPushPollTimer = null;

function kaspiPricingPostJson(path, payload) {
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  }).then(async (response) => {
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.message || "Kaspi repricing запрос завершился ошибкой.");
    }
    return data;
  }).catch((error) => {
    const message = String(error?.message || "");
    if (message === "Failed to fetch") {
      throw new Error("Не удалось подключиться к локальному серверу DOS Seller.");
    }
    throw error;
  });
}

function kaspiPricingSummaryRequest(payload = {}) {
  return {
    ...payload,
    includeItems: false,
  };
}

function kaspiPricingSetStatus(message, kind = "muted") {
  if (!kaspiPricingStatus) {
    return;
  }
  kaspiPricingStatus.textContent = message;
  kaspiPricingStatus.className = `status-box ${kind}`;
}

function kaspiPricingSetSummary(message, kind = "muted") {
  if (!kaspiPricingSummary) {
    return;
  }
  kaspiPricingSummary.textContent = message;
  if (kaspiPricingSummary.classList.contains("minor-copy")) {
    return;
  }
  kaspiPricingSummary.className = `status-box ${kind}`;
}

function kaspiPricingSetAutoStatus(message, kind = "muted") {
  if (!kaspiPricingAutoStatus) {
    return;
  }
  kaspiPricingAutoStatus.textContent = message;
  kaspiPricingAutoStatus.className = `status-box ${kind}`;
}

function kaspiPricingSetCabinetStatus(message, kind = "muted") {
  if (!kaspiPricingCabinetStatus) {
    return;
  }
  kaspiPricingCabinetStatus.textContent = message;
  kaspiPricingCabinetStatus.className = `status-box ${kind}`;
}

function kaspiPricingSetPushStatus(message, kind = "muted") {
  if (!kaspiPricingPushStatus) {
    return;
  }
  kaspiPricingPushStatus.textContent = message;
  kaspiPricingPushStatus.className = `status-box ${kind}`;
}

function kaspiPricingSetProgress({
  active,
  title = "Операция",
  percent = 0,
  note = "",
  indeterminate = false,
}) {
  if (!kaspiPricingProgress || !kaspiPricingProgressBar || !kaspiPricingProgressTitle || !kaspiPricingProgressValue || !kaspiPricingProgressNote) {
    return;
  }
  kaspiPricingProgress.classList.toggle("hidden", !active);
  if (!active) {
    kaspiPricingProgressBar.style.width = "0%";
    kaspiPricingProgressBar.classList.remove("indeterminate");
    kaspiPricingProgressValue.textContent = "0%";
    kaspiPricingProgressNote.textContent = "Ожидание запуска операции.";
    return;
  }

  const safePercent = Math.max(0, Math.min(100, Number(percent) || 0));
  kaspiPricingProgressTitle.textContent = title;
  kaspiPricingProgressValue.textContent = `${Math.round(safePercent)}%`;
  kaspiPricingProgressNote.textContent = note;
  kaspiPricingProgressBar.classList.toggle("indeterminate", indeterminate);
  kaspiPricingProgressBar.style.width = indeterminate ? "70%" : `${safePercent}%`;
}

function kaspiPricingStartProgress(title, note) {
  if (kaspiPricingProgressTimer) {
    window.clearInterval(kaspiPricingProgressTimer);
    kaspiPricingProgressTimer = null;
  }
  let percent = 14;
  let direction = 1;
  kaspiPricingSetProgress({
    active: true,
    title,
    percent,
    note,
    indeterminate: true,
  });
  kaspiPricingProgressTimer = window.setInterval(() => {
    percent += direction * 7;
    if (percent >= 82) {
      percent = 82;
      direction = -1;
    } else if (percent <= 28) {
      percent = 28;
      direction = 1;
    }
    kaspiPricingSetProgress({
      active: true,
      title,
      percent,
      note,
      indeterminate: true,
    });
  }, 450);
}

function kaspiPricingFinishProgress(title, note) {
  if (kaspiPricingProgressTimer) {
    window.clearInterval(kaspiPricingProgressTimer);
    kaspiPricingProgressTimer = null;
  }
  kaspiPricingSetProgress({
    active: true,
    title,
    percent: 100,
    note,
    indeterminate: false,
  });
}

function kaspiSetSubmode(mode) {
  kaspiPricingState.submode = mode === "pricing" ? "pricing" : "waybills";
  if (kaspiWaybillsPanel) {
    kaspiWaybillsPanel.classList.toggle("hidden", kaspiPricingState.submode !== "waybills");
  }
  if (kaspiPricingPanel) {
    kaspiPricingPanel.classList.toggle("hidden", kaspiPricingState.submode !== "pricing");
  }
  if (kaspiWaybillsTab) {
    kaspiWaybillsTab.className = kaspiPricingState.submode === "waybills" ? "mode-pill active" : "mode-pill ghost";
  }
  if (kaspiPricingTab) {
    kaspiPricingTab.className = kaspiPricingState.submode === "pricing" ? "mode-pill active" : "mode-pill ghost";
  }
}

function kaspiPricingApplyPayload(payload) {
  kaspiPricingState.groupQuery = payload.groupQuery || "";
  kaspiPricingState.searchQuery = payload.searchQuery || "";
  kaspiPricingState.items = Array.isArray(payload.items)
    ? payload.items.map((item) => ({ ...item }))
    : [];
  kaspiPricingState.groups = Array.isArray(payload.groups)
    ? payload.groups.filter((group) => String(group || "").trim())
    : [];
  kaspiPricingState.feedUrl = payload.feedUrl || "/api/kaspi/pricing/feed.xml";
  kaspiPricingState.counts = payload.counts || kaspiPricingState.counts;
  kaspiPricingState.importedAt = payload.importedAt || null;
  kaspiPricingState.lastRepricedAt = payload.lastRepricedAt || null;

  if (kaspiPricingGroupFilterInput) {
    kaspiPricingGroupFilterInput.value = kaspiPricingState.groupQuery;
  }
  if (kaspiPricingSearchInput) {
    kaspiPricingSearchInput.value = kaspiPricingState.searchQuery;
  }
  if (kaspiPricingCountTotal) {
    kaspiPricingCountTotal.textContent = String(kaspiPricingState.counts.total || 0);
  }
  if (kaspiPricingCountEnabled) {
    kaspiPricingCountEnabled.textContent = String(kaspiPricingState.counts.enabled || 0);
  }
  if (kaspiPricingCountCardUrl) {
    kaspiPricingCountCardUrl.textContent = String(kaspiPricingState.counts.withCardUrl || 0);
  }
  if (kaspiPricingCountGroups) {
    kaspiPricingCountGroups.textContent = String(kaspiPricingState.counts.groups || 0);
  }
  kaspiPricingRenderGroups();
  kaspiPricingRenderToggleButton();
  kaspiPricingRenderProducts();
}

function kaspiPricingApplyAutoPayload(payload) {
  kaspiPricingState.auto = {
    ...kaspiPricingState.auto,
    ...(payload || {}),
  };
  if (kaspiPricingAutoIntervalInput && payload?.intervalMinutes) {
    kaspiPricingAutoIntervalInput.value = String(payload.intervalMinutes);
  }
  kaspiPricingRenderAutoStatus();
  kaspiPricingScheduleAutoStatusPoll();
}

function kaspiPricingApplyCabinetPayload(payload) {
  kaspiPricingState.cabinet = {
    ...kaspiPricingState.cabinet,
    ...(payload || {}),
  };
  kaspiPricingRenderCabinetStatus();
  kaspiPricingScheduleCabinetStatusPoll();
}

function kaspiPricingApplyPushPayload(payload) {
  const wasRunning = kaspiPricingState.push?.runInProgress === true;
  kaspiPricingState.push = {
    ...kaspiPricingState.push,
    ...(payload || {}),
  };
  if (kaspiPricingPushLimitInput && payload?.maxItems) {
    kaspiPricingPushLimitInput.value = String(payload.maxItems);
  }
  kaspiPricingRenderPushStatus();
  kaspiPricingSchedulePushStatusPoll();
  if (wasRunning && kaspiPricingState.push.runInProgress !== true) {
    kaspiPricingRefresh(false);
  }
}

function kaspiPricingAutoStatusLabel(status) {
  const labels = {
    stopped: "остановлен",
    waiting: "ожидание",
    running: "проверка рынка",
    error: "ошибка",
  };
  return labels[status] || status || "неизвестно";
}

function kaspiPricingCabinetStatusLabel(status) {
  const labels = {
    idle: "не проверялся",
    waiting_for_auth: "ожидает вход",
    authorized: "авторизован",
    failed: "ошибка",
  };
  return labels[status] || status || "неизвестно";
}

function kaspiPricingPushStatusLabel(status) {
  const labels = {
    idle: "не запускалась",
    dry_run: "предпросмотр",
    running: "отправка",
    completed: "готово",
    partial: "частично",
    failed: "ошибка",
  };
  return labels[status] || status || "неизвестно";
}

function kaspiPricingRenderAutoStatus() {
  const auto = kaspiPricingState.auto || {};
  const hasError = Boolean(auto.lastError);
  const isActive = auto.enabled === true || auto.runInProgress === true;

  if (kaspiPricingAutoStateValue) {
    kaspiPricingAutoStateValue.textContent = kaspiPricingAutoStatusLabel(auto.status);
  }
  if (kaspiPricingAutoGroupValue) {
    kaspiPricingAutoGroupValue.textContent = auto.groupQuery || "-";
  }
  if (kaspiPricingAutoLastRunValue) {
    kaspiPricingAutoLastRunValue.textContent = kaspiPricingFormatDateTime(auto.lastRunAt);
  }
  if (kaspiPricingAutoNextRunValue) {
    kaspiPricingAutoNextRunValue.textContent = kaspiPricingFormatDateTime(auto.nextRunAt);
  }
  if (kaspiPricingAutoCheckedValue) {
    kaspiPricingAutoCheckedValue.textContent = String(auto.lastCheckedCount || 0);
  }
  if (kaspiPricingAutoChangedValue) {
    kaspiPricingAutoChangedValue.textContent = String(auto.lastChangedCount || 0);
  }
  if (kaspiPricingAutoPushedValue) {
    kaspiPricingAutoPushedValue.textContent = String(auto.lastPushedCount || 0);
  }
  if (kaspiPricingAutoPushFailedValue) {
    kaspiPricingAutoPushFailedValue.textContent = String(auto.lastPushFailedCount || 0);
  }

  if (hasError) {
    kaspiPricingSetAutoStatus(`Ошибка автоцикла: ${auto.lastError}`, "error");
  } else if (auto.runInProgress) {
    kaspiPricingSetAutoStatus(`Автоцикл проверяет группу "${auto.groupQuery}".`, "muted");
  } else if (auto.enabled) {
    const changedLabel = auto.lastChangedCount
      ? ` Измененных позиций: ${auto.lastChangedCount}.`
      : "";
    const newChangedLabel = auto.lastNewChangedCount
      ? ` Новых за последний запуск: ${auto.lastNewChangedCount}.`
      : "";
    const pushedLabel = auto.lastPushedCount
      ? ` Отправлено в Kaspi: ${auto.lastPushedCount}.`
      : "";
    kaspiPricingSetAutoStatus(
      `Автоцикл запущен для группы "${auto.groupQuery}". Интервал: ${auto.intervalMinutes || 5} мин.${changedLabel}${newChangedLabel}${pushedLabel}`,
      "success",
    );
  } else {
    kaspiPricingSetAutoStatus("Автоцикл остановлен. Выберите группу, подтвердите правила и запустите проверку.", "muted");
  }

  if (kaspiPricingAutoStartButton) {
    kaspiPricingAutoStartButton.disabled = isActive;
  }
  if (kaspiPricingAutoStopButton) {
    kaspiPricingAutoStopButton.disabled = !isActive;
  }
  if (kaspiPricingAutoRunNowButton) {
    kaspiPricingAutoRunNowButton.disabled = auto.runInProgress === true;
  }
}

function kaspiPricingRenderCabinetStatus() {
  const cabinet = kaspiPricingState.cabinet || {};
  const hasError = Boolean(cabinet.lastError);
  const isRunning = cabinet.runInProgress === true;

  if (kaspiPricingCabinetStateValue) {
    kaspiPricingCabinetStateValue.textContent = kaspiPricingCabinetStatusLabel(cabinet.status);
  }
  if (kaspiPricingCabinetMerchantValue) {
    kaspiPricingCabinetMerchantValue.textContent = cabinet.merchantUid || "-";
  }
  if (kaspiPricingCabinetCityValue) {
    kaspiPricingCabinetCityValue.textContent = cabinet.cityId || "-";
  }
  if (kaspiPricingCabinetStoreValue) {
    kaspiPricingCabinetStoreValue.textContent = cabinet.storeId || "-";
  }
  if (kaspiPricingCabinetCheckedValue) {
    kaspiPricingCabinetCheckedValue.textContent = kaspiPricingFormatDateTime(cabinet.checkedAt);
  }

  if (hasError) {
    kaspiPricingSetCabinetStatus(`Ошибка авторизации Kaspi: ${cabinet.lastError}`, "error");
  } else if (isRunning) {
    kaspiPricingSetCabinetStatus("Открываю кабинет Kaspi. Если Chrome попросит вход, авторизуйтесь в кабинете продавца.", "muted");
  } else if (cabinet.status === "authorized") {
    kaspiPricingSetCabinetStatus("Кабинет Kaspi авторизован. Можно тестировать мониторинг и обновление цен.", "success");
  } else {
    kaspiPricingSetCabinetStatus("Авторизация кабинета еще не проверялась.", "muted");
  }

  if (kaspiPricingCabinetAuthButton) {
    kaspiPricingCabinetAuthButton.disabled = isRunning;
  }
  if (kaspiPricingCabinetRefreshButton) {
    kaspiPricingCabinetRefreshButton.disabled = isRunning;
  }
}

function kaspiPricingRenderPushStatus() {
  const push = kaspiPricingState.push || {};
  const hasError = Boolean(push.lastError);
  const isRunning = push.runInProgress === true;
  const planned = Number(push.plannedCount || 0);
  const sent = Number(push.pushedCount || 0);
  const failed = Number(push.failedCount || 0);

  if (kaspiPricingPushStateValue) {
    kaspiPricingPushStateValue.textContent = kaspiPricingPushStatusLabel(push.status);
  }
  if (kaspiPricingPushGroupValue) {
    kaspiPricingPushGroupValue.textContent = push.groupQuery || "-";
  }
  if (kaspiPricingPushPlannedValue) {
    kaspiPricingPushPlannedValue.textContent = String(planned);
  }
  if (kaspiPricingPushSentValue) {
    kaspiPricingPushSentValue.textContent = String(sent);
  }
  if (kaspiPricingPushFailedValue) {
    kaspiPricingPushFailedValue.textContent = String(failed);
  }
  if (kaspiPricingPushFinishedValue) {
    kaspiPricingPushFinishedValue.textContent = kaspiPricingFormatDateTime(push.finishedAt || push.startedAt);
  }

  if (hasError) {
    kaspiPricingSetPushStatus(`Ошибка отправки цен: ${push.lastError}`, "error");
  } else if (isRunning) {
    kaspiPricingSetPushStatus(`Идет отправка цен для группы "${push.groupQuery}". Отправлено: ${sent}/${planned}.`, "muted");
  } else if (push.status === "dry_run") {
    kaspiPricingSetPushStatus(`Предпросмотр готов. К отправке: ${planned} SKU, пропущено: ${push.skippedCount || 0}.`, planned ? "success" : "muted");
  } else if (push.status === "completed" || push.status === "partial") {
    kaspiPricingSetPushStatus(`Отправка завершена. Отправлено: ${sent}, ошибок: ${failed}, пропущено: ${push.skippedCount || 0}.`, failed ? "error" : "success");
  } else {
    kaspiPricingSetPushStatus("Сделайте проверку рынка, затем откройте предпросмотр отправки.", "muted");
  }

  kaspiPricingRenderPushResults();

  if (kaspiPricingPushPreviewButton) {
    kaspiPricingPushPreviewButton.disabled = isRunning;
  }
  if (kaspiPricingPushStartButton) {
    kaspiPricingPushStartButton.disabled = isRunning;
  }
  if (kaspiPricingPushRefreshButton) {
    kaspiPricingPushRefreshButton.disabled = isRunning;
  }
}

function kaspiPricingRenderPushResults() {
  if (!kaspiPricingPushResults) {
    return;
  }
  const push = kaspiPricingState.push || {};
  const items = Array.isArray(push.items) ? push.items : [];
  if (!items.length) {
    kaspiPricingPushResults.textContent = "Нет подготовленного плана отправки.";
    kaspiPricingPushResults.className = "status-box muted";
    return;
  }

  const visibleItems = items.slice(0, 6).map((item) => {
    const statusLabels = {
      pushed: "отправлено",
      submitted: "ожидает применения",
      accepted: "принято Kaspi",
      error: "ошибка",
      skipped: "пропуск",
      planned: "план",
    };
    const status = statusLabels[item.status] || "план";
    const priceLine = `${kaspiPricingFormatPrice(item.currentPrice)} -> ${kaspiPricingFormatPrice(item.suggestedPrice)}`;
    const message = item.message ? ` (${item.message})` : "";
    return `${item.sku}: ${priceLine}, ${status}${message}`;
  });
  const moreCount = Math.max(0, items.length - visibleItems.length);
  const moreLine = moreCount ? ` Еще SKU: ${moreCount}.` : "";
  kaspiPricingPushResults.textContent = `${visibleItems.join(" | ")}.${moreLine}`;
  kaspiPricingPushResults.className = `status-box ${push.lastError ? "error" : "muted"}`;
}

function kaspiPricingScheduleAutoStatusPoll() {
  const shouldPoll = kaspiPricingState.auto?.enabled === true || kaspiPricingState.auto?.runInProgress === true;
  if (!shouldPoll) {
    if (kaspiPricingAutoPollTimer) {
      window.clearInterval(kaspiPricingAutoPollTimer);
      kaspiPricingAutoPollTimer = null;
    }
    return;
  }
  if (kaspiPricingAutoPollTimer) {
    return;
  }
  kaspiPricingAutoPollTimer = window.setInterval(() => {
    kaspiPricingFetchAutoStatus(false);
  }, 10000);
}

function kaspiPricingScheduleCabinetStatusPoll() {
  const shouldPoll = kaspiPricingState.cabinet?.runInProgress === true;
  if (!shouldPoll) {
    if (kaspiPricingCabinetPollTimer) {
      window.clearInterval(kaspiPricingCabinetPollTimer);
      kaspiPricingCabinetPollTimer = null;
    }
    return;
  }
  if (kaspiPricingCabinetPollTimer) {
    return;
  }
  kaspiPricingCabinetPollTimer = window.setInterval(() => {
    kaspiPricingFetchCabinetStatus(false);
  }, 5000);
}

function kaspiPricingSchedulePushStatusPoll() {
  const shouldPoll = kaspiPricingState.push?.runInProgress === true;
  if (!shouldPoll) {
    if (kaspiPricingPushPollTimer) {
      window.clearInterval(kaspiPricingPushPollTimer);
      kaspiPricingPushPollTimer = null;
    }
    return;
  }
  if (kaspiPricingPushPollTimer) {
    return;
  }
  kaspiPricingPushPollTimer = window.setInterval(() => {
    kaspiPricingFetchPushStatus(false);
  }, 5000);
}

function kaspiPricingBuildSummary() {
  const parts = [
    `Всего SKU: ${kaspiPricingState.counts.total || 0}`,
    `Выбрано: ${kaspiPricingState.counts.visible || 0}`,
    `Включено: ${kaspiPricingState.counts.enabled || 0}`,
  ];
  if (kaspiPricingState.importedAt) {
    parts.push(`Каталог обновлен: ${new Date(kaspiPricingState.importedAt).toLocaleString("ru-RU")}`);
  }
  if (kaspiPricingState.lastRepricedAt) {
    parts.push(`Последняя проверка: ${new Date(kaspiPricingState.lastRepricedAt).toLocaleString("ru-RU")}`);
  }
  return parts.join(" | ");
}

function kaspiPricingFormatDateTime(value) {
  if (!value) {
    return "-";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return "-";
  }
  return parsed.toLocaleString("ru-RU");
}

function kaspiPricingFormatPrice(value) {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) {
    return "-";
  }
  return `${numeric.toLocaleString("ru-RU")} ₸`;
}

function kaspiPricingBuildRowState(item) {
  if (item.monitorError) {
    return { kind: "blocked", label: "ошибка мониторинга", detail: item.monitorError };
  }
  if (item.lastPricePushStatus === "error") {
    return {
      kind: "blocked",
      label: "ошибка отправки",
      detail: item.lastPricePushError || "Kaspi не принял изменение цены.",
    };
  }
  if (["submitted", "accepted", "pushed"].includes(item.lastPricePushStatus) && item.lastPricePushPrice === item.suggestedPrice) {
    const applyBefore = item.lastPricePushApplyBefore
      ? `до ${item.lastPricePushApplyBefore}`
      : "ожидаем протокол";
    return {
      kind: "warning",
      label: "ожидает Kaspi",
      detail: `${kaspiPricingFormatPrice(item.lastPricePushPrice)} ${applyBefore}`,
    };
  }
  if (item.lastPricePushStatus === "applied" && !(item.suggestedPrice && item.currentPrice && item.suggestedPrice !== item.currentPrice)) {
    return {
      kind: "done",
      label: "отправлено",
      detail: `${kaspiPricingFormatPrice(item.lastPricePushPrice)} ${kaspiPricingFormatDateTime(item.lastPricePushAt)}`,
    };
  }
  if (item.ownOfferIsLowest) {
    return {
      kind: "done",
      label: "наша минимальная",
      detail: item.competitorPrice
        ? `ближайший конкурент: ${kaspiPricingFormatPrice(item.competitorPrice)}`
        : `${item.marketSeller || "MiraCYL"}: ${kaspiPricingFormatPrice(item.marketPrice)}`,
    };
  }
  if (!item.publicCardUrl) {
    return { kind: "warning", label: "нет карточки", detail: "Не задана публичная карточка Kaspi." };
  }
  if (item.suggestedPrice && item.currentPrice && item.suggestedPrice !== item.currentPrice) {
    return {
      kind: "active",
      label: "нужна цена",
      detail: `${kaspiPricingFormatPrice(item.currentPrice)} → ${kaspiPricingFormatPrice(item.suggestedPrice)}`,
    };
  }
  if (item.marketPrice) {
    return {
      kind: "done",
      label: "без изменения",
      detail: `${item.marketSeller || "рынок"}: ${kaspiPricingFormatPrice(item.marketPrice)}`,
    };
  }
  return { kind: "warning", label: "не проверялось", detail: "Рынок еще не проверялся." };
}

function kaspiPricingEditablePayload() {
  return kaspiPricingState.items.map((item) => ({
    sku: item.sku,
    group: item.group || "",
    enabled: item.enabled === true,
    minPrice: item.minPrice ?? "",
    maxPrice: item.maxPrice ?? "",
    step: item.step || 100,
    publicCardUrl: item.publicCardUrl || "",
  }));
}

function kaspiPricingCurrentQueries() {
  const rawSearchQuery = kaspiPricingSearchInput ? kaspiPricingSearchInput.value.trim() : "";
  return {
    groupQuery: kaspiPricingGroupFilterInput ? kaspiPricingGroupFilterInput.value.trim() : "",
    searchQuery: kaspiPricingFirstSku(rawSearchQuery),
  };
}

function kaspiPricingFirstSku(value) {
  const rawValue = String(value || "").trim();
  if (!rawValue) {
    return "";
  }
  const withoutUrl = rawValue.replace(/https:\/\/kaspi\.kz\/shop\/p\/\S+/g, " ");
  const tokens = withoutUrl
    .split(/[\s,;]+/)
    .map((token) => token.trim().replace(/^[:,-]+|[:,-]+$/g, ""))
    .filter(Boolean);
  return tokens.find((token) => /\d/.test(token)) || tokens[0] || "";
}

function kaspiPricingCurrentScopeStats() {
  const counts = kaspiPricingState.counts || {};
  const visibleItems = Array.isArray(kaspiPricingState.items) ? kaspiPricingState.items : [];
  const enabledItems = visibleItems.filter((item) => item.enabled === true);
  const enabledWithCardUrl = enabledItems.filter((item) => String(item.publicCardUrl || "").trim());
  return {
    visible: Number(counts.visible ?? visibleItems.length) || 0,
    enabled: Number(counts.visibleEnabled ?? enabledItems.length) || 0,
    enabledWithCardUrl: Number(counts.visibleWithCardUrl ?? enabledWithCardUrl.length) || 0,
  };
}

function kaspiPricingPositionLabel(item) {
  const position = Number(item.ownOfferPosition || 0);
  const offerCount = Number(item.offerCount || 0);
  if (!position) {
    return "-";
  }
  return offerCount ? `${position} из ${offerCount}` : String(position);
}

function kaspiPricingPositionClass(item) {
  const position = Number(item.ownOfferPosition || 0);
  if (!position) {
    return "unknown";
  }
  if (position === 1) {
    return "good";
  }
  if (position <= 3) {
    return "warn";
  }
  return "bad";
}

function kaspiPricingCreateMoneyInput(item, field, fallback = "") {
  const input = document.createElement("input");
  input.type = "number";
  input.min = "0";
  input.step = "1";
  input.className = "kaspi-pricing-money-input";
  input.value = item[field] ?? fallback;
  input.addEventListener("input", () => {
    item[field] = input.value === "" ? null : Number(input.value);
  });
  return input;
}

function kaspiPricingRenderGroups() {
  if (!kaspiPricingGroupsList) {
    return;
  }
  kaspiPricingGroupsList.replaceChildren();
  if (!kaspiPricingState.groups.length) {
    return;
  }

  kaspiPricingState.groups.forEach((group) => {
    const isExpanded = kaspiPricingState.expandedGroup === group;
    const groupCard = document.createElement("div");
    groupCard.className = `kaspi-pricing-group-card${isExpanded ? " active" : ""}`;

    const button = document.createElement("button");
    button.type = "button";
    button.className = `ghost kaspi-pricing-group-chip${isExpanded ? " active" : ""}`;
    button.setAttribute("aria-expanded", isExpanded ? "true" : "false");

    const title = document.createElement("span");
    title.textContent = group;
    const hint = document.createElement("small");
    hint.textContent = isExpanded ? "товары показаны" : "показать товары";
    button.append(title, hint);

    button.addEventListener("click", () => {
      if (kaspiPricingGroupFilterInput) {
        kaspiPricingGroupFilterInput.value = group;
      }
      if (kaspiPricingSearchInput) {
        kaspiPricingSearchInput.value = "";
      }
      if (kaspiPricingState.expandedGroup === group) {
        kaspiPricingState.expandedGroup = "";
        kaspiPricingState.items = [];
        kaspiPricingRenderGroups();
        kaspiPricingRenderProducts();
        return;
      }
      kaspiPricingLoadGroupItems(group, true);
    });

    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "ghost kaspi-pricing-group-delete-button";
    deleteButton.textContent = "Удалить";
    deleteButton.addEventListener("click", () => {
      kaspiPricingDeleteGroup(group);
    });

    groupCard.append(button, deleteButton);
    kaspiPricingGroupsList.append(groupCard);
  });
}

function kaspiPricingRenderToggleButton() {
  if (!kaspiPricingToggleResultsButton) {
    return;
  }
  kaspiPricingToggleResultsButton.classList.add("hidden");
  kaspiPricingToggleResultsButton.disabled = true;
}

function kaspiPricingRenderProducts() {
  if (!kaspiPricingResults) {
    return;
  }
  kaspiPricingResults.replaceChildren();
  const counts = kaspiPricingState.counts || {};
  const summary = document.createElement("div");
  summary.className = "kaspi-pricing-summary-strip";
  [
    ["Выбрано", counts.visible || 0],
    ["Демпинг", counts.visibleEnabled || 0],
    ["С карточкой", counts.visibleWithCardUrl || 0],
    ["К отправке", counts.visiblePendingChanged || 0],
  ].forEach(([label, value]) => {
    const item = document.createElement("span");
    item.innerHTML = `${label}: <strong>${value}</strong>`;
    summary.append(item);
  });
  kaspiPricingResults.append(summary);

  const expandedGroup = String(kaspiPricingState.expandedGroup || "").trim();
  if (!expandedGroup) {
    const empty = document.createElement("div");
    empty.className = "empty-box kaspi-pricing-group-empty";
    empty.textContent = kaspiPricingState.groups.length
      ? "Раскройте группу ниже, чтобы увидеть товары."
      : "Групп пока нет. Добавьте SKU в рабочую группу.";
    kaspiPricingResults.append(empty);
    kaspiPricingSetSummary(kaspiPricingBuildSummary(), "success");
    return;
  }

  const head = document.createElement("div");
  head.className = "kaspi-pricing-results-head";
  const headText = document.createElement("div");
  const label = document.createElement("p");
  label.className = "block-label";
  label.textContent = `Товары группы: ${expandedGroup}`;
  const note = document.createElement("p");
  note.className = "minor-copy";
  note.textContent = "Нажмите SKU в списке, чтобы подставить его в правила.";
  headText.append(label, note);
  head.append(headText);
  kaspiPricingResults.append(head);

  if (kaspiPricingState.groupItemsLoading) {
    const loading = document.createElement("div");
    loading.className = "status-box muted";
    loading.textContent = "Загружаю товары группы...";
    kaspiPricingResults.append(loading);
    kaspiPricingSetSummary(kaspiPricingBuildSummary(), "success");
    return;
  }

  const visibleItems = Array.isArray(kaspiPricingState.items)
    ? kaspiPricingState.items
    : [];
  if (!visibleItems.length) {
    const empty = document.createElement("div");
    empty.className = "empty-box kaspi-pricing-group-empty";
    empty.textContent = "В этой группе пока нет товаров.";
    kaspiPricingResults.append(empty);
    kaspiPricingSetSummary(kaspiPricingBuildSummary(), "success");
    return;
  }

  const wrap = document.createElement("div");
  wrap.className = "kaspi-pricing-table-wrap compact";
  const table = document.createElement("table");
  table.className = "kaspi-pricing-table compact";
  const thead = document.createElement("thead");
  const headerRow = document.createElement("tr");
  ["Товар", "Позиция", "Цена", "Рынок", "Правила", "Действие"].forEach((title) => {
    const th = document.createElement("th");
    th.textContent = title;
    headerRow.append(th);
  });
  thead.append(headerRow);
  const tbody = document.createElement("tbody");

  visibleItems.forEach((item) => {
    const rowState = kaspiPricingBuildRowState(item);
    const row = document.createElement("tr");
    if (rowState.kind === "active") {
      row.classList.add("has-change");
    }
    if (rowState.kind === "blocked") {
      row.classList.add("has-error");
    }

    const productCell = document.createElement("td");
    const product = document.createElement("div");
    product.className = "kaspi-pricing-product";
    const model = document.createElement("strong");
    model.textContent = item.model || "Без названия";
    const sku = document.createElement("button");
    sku.type = "button";
    sku.className = "link-button kaspi-pricing-sku-button";
    sku.textContent = item.sku || "-";
    sku.addEventListener("click", () => kaspiPricingSelectProductForRules(item));
    const meta = document.createElement("span");
    meta.textContent = [item.brand, item.group].filter(Boolean).join(" | ");
    product.append(model, sku, meta);
    productCell.append(product);
    row.append(productCell);

    const positionCell = document.createElement("td");
    const position = document.createElement("span");
    position.className = `kaspi-pricing-position ${kaspiPricingPositionClass(item)}`;
    position.textContent = kaspiPricingPositionLabel(item);
    const status = document.createElement("small");
    status.textContent = rowState.label;
    positionCell.append(position, status);
    row.append(positionCell);

    const priceCell = document.createElement("td");
    priceCell.append(
      kaspiPricingLine("Текущая", kaspiPricingFormatPrice(item.currentPrice)),
      kaspiPricingLine("Новая", kaspiPricingFormatPrice(item.suggestedPrice)),
    );
    row.append(priceCell);

    const marketCell = document.createElement("td");
    marketCell.append(
      kaspiPricingLine("Мин.", kaspiPricingFormatPrice(item.marketPrice)),
      kaspiPricingLine("Продавец", item.marketSeller || "-"),
      kaspiPricingLine("Конкурент", item.competitorPrice ? kaspiPricingFormatPrice(item.competitorPrice) : "-"),
    );
    row.append(marketCell);

    const rulesCell = document.createElement("td");
    rulesCell.append(
      kaspiPricingLine("Демпинг", item.enabled ? "вкл" : "выкл"),
      kaspiPricingLine("Мин.", kaspiPricingFormatPrice(item.minPrice)),
      kaspiPricingLine("Макс.", kaspiPricingFormatPrice(item.maxPrice)),
      kaspiPricingLine("Шаг", `${item.step || 1} тг`),
    );
    row.append(rulesCell);

    const actionCell = document.createElement("td");
    const selectButton = document.createElement("button");
    selectButton.type = "button";
    selectButton.className = "ghost";
    selectButton.textContent = "Выбрать";
    selectButton.addEventListener("click", () => kaspiPricingSelectProductForRules(item));
    actionCell.append(selectButton);
    if (item.publicCardUrl) {
      const cardLink = document.createElement("a");
      cardLink.href = item.publicCardUrl;
      cardLink.target = "_blank";
      cardLink.rel = "noopener";
      cardLink.textContent = "Карточка";
      actionCell.append(cardLink);
    }
    const removeButton = document.createElement("button");
    removeButton.type = "button";
    removeButton.className = "ghost kaspi-pricing-item-remove-button";
    removeButton.textContent = "Убрать";
    removeButton.addEventListener("click", () => kaspiPricingRemoveSkuFromGroup(item));
    actionCell.append(removeButton);
    row.append(actionCell);

    tbody.append(row);
  });

  table.append(thead, tbody);
  wrap.append(table);
  kaspiPricingResults.append(wrap);
  kaspiPricingSetSummary(kaspiPricingBuildSummary(), "success");
}

function kaspiPricingLine(label, value) {
  const line = document.createElement("span");
  line.className = "kaspi-pricing-cell-line";
  const labelNode = document.createElement("small");
  labelNode.textContent = `${label}:`;
  const valueNode = document.createElement("strong");
  valueNode.textContent = String(value || "-");
  line.append(labelNode, valueNode);
  return line;
}

function kaspiPricingSelectProductForRules(item) {
  if (!item) {
    return;
  }
  if (kaspiPricingGroupFilterInput) {
    kaspiPricingGroupFilterInput.value = item.group || kaspiPricingState.expandedGroup || "";
  }
  if (kaspiPricingSearchInput) {
    kaspiPricingSearchInput.value = item.sku || "";
  }
  if (kaspiPricingBulkEnabledSelect) {
    kaspiPricingBulkEnabledSelect.value = item.enabled ? "on" : "off";
  }
  if (kaspiPricingBulkMinInput) {
    kaspiPricingBulkMinInput.value = item.minPrice ?? "";
  }
  if (kaspiPricingBulkMaxInput) {
    kaspiPricingBulkMaxInput.value = item.maxPrice ?? "";
  }
  if (kaspiPricingBulkStepInput) {
    kaspiPricingBulkStepInput.value = item.step || 1;
  }
  kaspiPricingSetStatus(`SKU ${item.sku || ""} выбран для настройки правил.`, "success");
}

async function kaspiPricingLoadGroupItems(group, showStatus = true) {
  const normalizedGroup = String(group || "").trim();
  if (!normalizedGroup) {
    return;
  }
  kaspiPricingState.expandedGroup = normalizedGroup;
  kaspiPricingState.groupItemsLoading = true;
  if (kaspiPricingGroupFilterInput) {
    kaspiPricingGroupFilterInput.value = normalizedGroup;
  }
  if (kaspiPricingSearchInput) {
    kaspiPricingSearchInput.value = "";
  }
  kaspiPricingRenderGroups();
  kaspiPricingRenderProducts();
  if (showStatus) {
    kaspiPricingSetStatus(`Загружаю товары группы "${normalizedGroup}"...`, "muted");
  }

  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/state", {
      groupQuery: normalizedGroup,
      searchQuery: "",
      includeItems: true,
    });
    kaspiPricingApplyPayload(payload);
    kaspiPricingState.expandedGroup = normalizedGroup;
    kaspiPricingState.groupItemsLoading = false;
    kaspiPricingRenderGroups();
    kaspiPricingRenderProducts();
    if (showStatus) {
      kaspiPricingSetStatus(`Группа "${normalizedGroup}" раскрыта.`, "success");
    }
  } catch (error) {
    kaspiPricingState.groupItemsLoading = false;
    kaspiPricingRenderGroups();
    kaspiPricingRenderProducts();
    kaspiPricingSetStatus(error.message || "Не удалось загрузить товары группы.", "error");
  }
}

async function kaspiPricingRefresh(showSuccess = true) {
  kaspiPricingRefreshButton.disabled = true;
  kaspiPricingSetStatus("Загружаю repricing-каталог Kaspi...", "muted");
  kaspiPricingStartProgress("Обновление каталога", "Читаю текущее состояние repricing.");
  try {
    const queries = kaspiPricingCurrentQueries();
    if (queries.groupQuery !== kaspiPricingState.expandedGroup) {
      kaspiPricingState.expandedGroup = "";
      kaspiPricingState.items = [];
    }
    const payload = await kaspiPricingPostJson(
      "/api/kaspi/pricing/state",
      kaspiPricingSummaryRequest(queries),
    );
    kaspiPricingApplyPayload(payload);
    if (kaspiPricingState.expandedGroup) {
      await kaspiPricingLoadGroupItems(kaspiPricingState.expandedGroup, false);
    }
    kaspiPricingFinishProgress("Обновление каталога", `Загружено SKU: ${payload.counts?.visible || 0}.`);
    if (showSuccess) {
      kaspiPricingSetStatus("Каталог repricing обновлен.", "success");
    }
  } catch (error) {
    kaspiPricingFinishProgress("Обновление каталога", error.message || "Не удалось обновить каталог.");
    kaspiPricingSetStatus(error.message || "Не удалось загрузить repricing-каталог.", "error");
  } finally {
    kaspiPricingRefreshButton.disabled = false;
  }
}

async function kaspiPricingImport() {
  const file = kaspiPricingFileInput?.files?.[0];
  if (!file) {
    kaspiPricingSetStatus("Сначала выберите файл каталога Kaspi.", "error");
    return;
  }
  kaspiPricingImportButton.disabled = true;
  kaspiPricingSetStatus("Импортирую каталог Kaspi...", "muted");
  kaspiPricingStartProgress("Импорт каталога", "Загружаю полный актуальный каталог Kaspi.");
  try {
    const xmlText = await file.text();
    const payload = await kaspiPricingPostJson(
      "/api/kaspi/pricing/import",
      kaspiPricingSummaryRequest({ xmlText }),
    );
    kaspiPricingApplyPayload(payload);
    kaspiPricingFinishProgress("Импорт каталога", `Импортировано SKU: ${payload.counts?.total || 0}.`);
    kaspiPricingSetStatus("Каталог Kaspi импортирован.", "success");
  } catch (error) {
    kaspiPricingFinishProgress("Импорт каталога", error.message || "Не удалось импортировать каталог.");
    kaspiPricingSetStatus(error.message || "Не удалось импортировать каталог.", "error");
  } finally {
    kaspiPricingImportButton.disabled = false;
  }
}

async function kaspiPricingSave() {
  kaspiPricingSaveButton.disabled = true;
  kaspiPricingSetStatus("Сохраняю правила repricing...", "muted");
  kaspiPricingStartProgress("Сохранение правил", "Сохраняю текущие настройки по выбранной группе.");
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/save", {
      items: kaspiPricingEditablePayload(),
      ...kaspiPricingCurrentQueries(),
      includeItems: false,
    });
    kaspiPricingApplyPayload(payload);
    kaspiPricingFinishProgress("Сохранение правил", `Сохранено правил: ${payload.savedCount || 0}.`);
    kaspiPricingSetStatus(`Правила repricing сохранены: ${payload.savedCount || 0}.`, "success");
  } catch (error) {
    kaspiPricingFinishProgress("Сохранение правил", error.message || "Не удалось сохранить правила repricing.");
    kaspiPricingSetStatus(error.message || "Не удалось сохранить правила repricing.", "error");
  } finally {
    kaspiPricingSaveButton.disabled = false;
  }
}

async function kaspiPricingAssignGroupBySku() {
  const groupName = (
    kaspiPricingGroupNameInput?.value
    || kaspiPricingGroupFilterInput?.value
    || ""
  ).trim();
  const skuText = (
    kaspiPricingGroupSkusInput?.value
    || kaspiPricingSearchInput?.value
    || ""
  ).trim();
  if (!groupName) {
    kaspiPricingSetStatus("Укажите название группы.", "error");
    return;
  }
  if (!skuText) {
    kaspiPricingSetStatus("Введите SKU или ссылку Kaspi, которую нужно добавить в группу.", "error");
    return;
  }

  kaspiPricingGroupApplyButton.disabled = true;
  kaspiPricingSetStatus("Добавляю товары в группу...", "muted");
  kaspiPricingStartProgress("Создание группы", `Добавляю товары в группу "${groupName}".`);
  try {
    if (kaspiPricingGroupFilterInput) {
      kaspiPricingGroupFilterInput.value = groupName;
    }
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/group-assign", {
      groupName,
      skuText,
      groupQuery: groupName,
      searchQuery: kaspiPricingFirstSku(skuText),
      includeItems: false,
    });
    kaspiPricingApplyPayload(payload);
    await kaspiPricingLoadGroupItems(groupName, false);
    const missingCount = Array.isArray(payload.missingSkus) ? payload.missingSkus.length : 0;
    kaspiPricingFinishProgress(
      "Создание группы",
      missingCount > 0
        ? `Группа создана. Обновлено: ${payload.assignedCount || 0}, не найдены: ${missingCount}.`
        : `Группа создана. Добавлено товаров: ${payload.assignedCount || 0}.`,
    );
    kaspiPricingSetStatus(
      missingCount > 0
        ? `В группу "${groupName}" добавлено товаров: ${payload.assignedCount || 0}. Не найдены: ${missingCount}.`
        : `В группу "${groupName}" добавлено товаров: ${payload.assignedCount || 0}.`,
      "success",
    );
  } catch (error) {
    kaspiPricingFinishProgress("Создание группы", error.message || "Не удалось добавить товары в группу.");
    kaspiPricingSetStatus(error.message || "Не удалось добавить товары в группу.", "error");
  } finally {
    kaspiPricingGroupApplyButton.disabled = false;
  }
}

async function kaspiPricingDeleteGroup(groupName) {
  const normalizedGroup = String(groupName || "").trim();
  if (!normalizedGroup) {
    kaspiPricingSetStatus("Выберите группу для удаления.", "error");
    return;
  }
  const confirmed = window.confirm(
    `Удалить группу "${normalizedGroup}"? SKU останутся в прайс-листе, но будут убраны из группы.`,
  );
  if (!confirmed) {
    return;
  }

  kaspiPricingSetStatus(`Удаляю группу "${normalizedGroup}"...`, "muted");
  kaspiPricingStartProgress("Удаление группы", `Снимаю группу "${normalizedGroup}" с товаров.`);
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/group-delete", {
      groupName: normalizedGroup,
      includeItems: false,
    });
    if (kaspiPricingState.expandedGroup === normalizedGroup) {
      kaspiPricingState.expandedGroup = "";
      kaspiPricingState.items = [];
    }
    if (kaspiPricingGroupFilterInput?.value.trim() === normalizedGroup) {
      kaspiPricingGroupFilterInput.value = "";
    }
    kaspiPricingApplyPayload(payload);
    kaspiPricingFinishProgress(
      "Удаление группы",
      `Группа удалена. Товаров снято с группы: ${payload.deletedCount || 0}.`,
    );
    kaspiPricingSetStatus(
      payload.autoStopped
        ? `Группа "${normalizedGroup}" удалена, автоцикл по ней остановлен.`
        : `Группа "${normalizedGroup}" удалена.`,
      "success",
    );
  } catch (error) {
    kaspiPricingFinishProgress("Удаление группы", error.message || "Не удалось удалить группу.");
    kaspiPricingSetStatus(error.message || "Не удалось удалить группу.", "error");
  }
}

async function kaspiPricingRemoveSkuFromGroup(item) {
  const sku = String(item?.sku || "").trim();
  const groupName = String(item?.group || kaspiPricingState.expandedGroup || "").trim();
  if (!sku || !groupName) {
    kaspiPricingSetStatus("Не удалось определить SKU или группу для удаления.", "error");
    return;
  }
  const confirmed = window.confirm(`Убрать SKU ${sku} из группы "${groupName}"?`);
  if (!confirmed) {
    return;
  }

  kaspiPricingSetStatus(`Убираю SKU ${sku} из группы "${groupName}"...`, "muted");
  kaspiPricingStartProgress("Удаление SKU", `Снимаю группу с SKU ${sku}.`);
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/group-remove-items", {
      groupName,
      skus: [sku],
      includeItems: false,
    });
    kaspiPricingApplyPayload(payload);
    if ((payload.counts?.visible || 0) > 0) {
      kaspiPricingState.expandedGroup = groupName;
      await kaspiPricingLoadGroupItems(groupName, false);
    } else {
      kaspiPricingState.expandedGroup = "";
      kaspiPricingState.items = [];
      kaspiPricingRenderGroups();
      kaspiPricingRenderProducts();
    }
    kaspiPricingFinishProgress("Удаление SKU", `Из группы убрано SKU: ${payload.removedCount || 0}.`);
    kaspiPricingSetStatus(`SKU ${sku} убран из группы "${groupName}".`, "success");
  } catch (error) {
    kaspiPricingFinishProgress("Удаление SKU", error.message || "Не удалось убрать SKU из группы.");
    kaspiPricingSetStatus(error.message || "Не удалось убрать SKU из группы.", "error");
  }
}

async function kaspiPricingApplyBulkRules() {
  const queries = kaspiPricingCurrentQueries();
  if (!queries.groupQuery) {
    kaspiPricingSetStatus("Сначала выберите группу для правила.", "error");
    return;
  }

  const payload = {
    ...queries,
    includeItems: false,
    enabled: kaspiPricingBulkEnabledSelect ? kaspiPricingBulkEnabledSelect.value !== "off" : true,
    minPrice: kaspiPricingBulkMinInput && kaspiPricingBulkMinInput.value !== ""
      ? Number(kaspiPricingBulkMinInput.value)
      : "",
    maxPrice: kaspiPricingBulkMaxInput && kaspiPricingBulkMaxInput.value !== ""
      ? Number(kaspiPricingBulkMaxInput.value)
      : "",
    step: kaspiPricingBulkStepInput ? Number(kaspiPricingBulkStepInput.value || 1) : 1,
  };
  const isSkuRule = Boolean(queries.searchQuery);
  const ruleTitle = isSkuRule ? "Правило SKU" : "Правила группы";
  const ruleScope = isSkuRule ? `SKU ${queries.searchQuery}` : `группы "${queries.groupQuery}"`;

  kaspiPricingBulkApplyButton.disabled = true;
  kaspiPricingSetStatus(`Сохраняю правила для ${ruleScope}...`, "muted");
  kaspiPricingStartProgress(
    ruleTitle,
    `${ruleScope}: шаг ${payload.step} тг.`,
  );
  try {
    const response = await kaspiPricingPostJson("/api/kaspi/pricing/bulk-rules", payload);
    kaspiPricingApplyPayload(response);
    if (kaspiPricingState.expandedGroup === queries.groupQuery) {
      await kaspiPricingLoadGroupItems(queries.groupQuery, false);
    }
    kaspiPricingFinishProgress(
      ruleTitle,
      `Правила сохранены для ${response.updatedCount || 0} SKU.`,
    );
    kaspiPricingSetStatus(
      `Правила сохранены для ${ruleScope}. Обновлено SKU: ${response.updatedCount || 0}.`,
      "success",
    );
  } catch (error) {
    kaspiPricingFinishProgress(ruleTitle, error.message || "Не удалось сохранить правила.");
    kaspiPricingSetStatus(error.message || "Не удалось сохранить правила.", "error");
  } finally {
    kaspiPricingBulkApplyButton.disabled = false;
  }
}

async function kaspiPricingReprice() {
  const groupQuery = kaspiPricingCurrentQueries().groupQuery;
  if (!groupQuery) {
    kaspiPricingSetStatus("Сначала выберите группу для проверки рынка.", "error");
    return;
  }

  kaspiPricingRepriceButton.disabled = true;
  kaspiPricingSetStatus("Проверяю публичные карточки Kaspi...", "muted");
  kaspiPricingStartProgress(
    "Проверка рынка",
    "Проверяю выбранную группу и пересчитываю целевые цены.",
  );
  try {
    const payload = await kaspiPricingPostJson(
      "/api/kaspi/pricing/reprice",
      kaspiPricingSummaryRequest({ groupQuery, searchQuery: "" }),
    );
    kaspiPricingApplyPayload(payload);
    kaspiPricingState.expandedGroup = groupQuery;
    await kaspiPricingLoadGroupItems(groupQuery, false);
    kaspiPricingFinishProgress(
      "Проверка рынка",
      `Проверено SKU: ${payload.checkedCount || 0}. Изменений: ${payload.changedCount || 0}.`,
    );
    kaspiPricingSetStatus(
      `Проверено SKU: ${payload.checkedCount || 0}. Цен с изменением: ${payload.changedCount || 0}.`,
      "success",
    );
  } catch (error) {
    kaspiPricingFinishProgress("Проверка рынка", error.message || "Не удалось проверить рынок Kaspi.");
    kaspiPricingSetStatus(error.message || "Не удалось проверить рынок Kaspi.", "error");
  } finally {
    kaspiPricingRepriceButton.disabled = false;
  }
}

async function kaspiPricingBuildFeed() {
  kaspiPricingBuildFeedButton.disabled = true;
  kaspiPricingSetStatus("Готовлю обновление цен Kaspi...", "muted");
  kaspiPricingStartProgress("Обновление цен", "Собираю итоговые цены по текущему каталогу.");
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/feed/build", {});
    kaspiPricingState.feedUrl = payload.feedUrl || kaspiPricingState.feedUrl;
    kaspiPricingFinishProgress("Обновление цен", `Цены подготовлены. SKU: ${payload.itemCount || 0}.`);
    kaspiPricingSetStatus(`Цены подготовлены. SKU: ${payload.itemCount || 0}.`, "success");
  } catch (error) {
    kaspiPricingFinishProgress("Обновление цен", error.message || "Не удалось подготовить цены.");
    kaspiPricingSetStatus(error.message || "Не удалось подготовить цены.", "error");
  } finally {
    kaspiPricingBuildFeedButton.disabled = false;
  }
}

async function kaspiPricingFetchAutoStatus(showMessage = false) {
  if (kaspiPricingAutoRefreshButton) {
    kaspiPricingAutoRefreshButton.disabled = true;
  }
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/auto/status", {});
    kaspiPricingApplyAutoPayload(payload);
    if (showMessage) {
      kaspiPricingSetAutoStatus("Статус автоцикла обновлен.", payload.lastError ? "error" : "success");
    }
  } catch (error) {
    kaspiPricingSetAutoStatus(error.message || "Не удалось обновить статус автоцикла.", "error");
  } finally {
    if (kaspiPricingAutoRefreshButton) {
      kaspiPricingAutoRefreshButton.disabled = false;
    }
  }
}

async function kaspiPricingFetchCabinetStatus(showMessage = false) {
  if (kaspiPricingCabinetRefreshButton) {
    kaspiPricingCabinetRefreshButton.disabled = true;
  }
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/cabinet/status", {});
    kaspiPricingApplyCabinetPayload(payload);
    if (showMessage) {
      kaspiPricingSetCabinetStatus(
        payload.lastError ? `Ошибка авторизации Kaspi: ${payload.lastError}` : "Статус кабинета обновлен.",
        payload.lastError ? "error" : "success",
      );
    }
  } catch (error) {
    kaspiPricingSetCabinetStatus(error.message || "Не удалось обновить статус кабинета Kaspi.", "error");
  } finally {
    if (kaspiPricingCabinetRefreshButton) {
      kaspiPricingCabinetRefreshButton.disabled = false;
    }
  }
}

async function kaspiPricingFetchPushStatus(showMessage = false) {
  if (kaspiPricingPushRefreshButton) {
    kaspiPricingPushRefreshButton.disabled = true;
  }
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/push/status", {});
    kaspiPricingApplyPushPayload(payload);
    if (showMessage) {
      kaspiPricingSetPushStatus(
        payload.lastError ? `Ошибка отправки цен: ${payload.lastError}` : "Статус отправки обновлен.",
        payload.lastError ? "error" : "success",
      );
    }
  } catch (error) {
    kaspiPricingSetPushStatus(error.message || "Не удалось обновить статус отправки цен.", "error");
  } finally {
    if (kaspiPricingPushRefreshButton) {
      kaspiPricingPushRefreshButton.disabled = false;
    }
  }
}

async function kaspiPricingStartCabinetAuthorization() {
  if (kaspiPricingCabinetAuthButton) {
    kaspiPricingCabinetAuthButton.disabled = true;
  }
  kaspiPricingSetCabinetStatus("Запускаю проверку авторизации Kaspi seller...", "muted");
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/cabinet/auth-start", {});
    kaspiPricingApplyCabinetPayload(payload);
  } catch (error) {
    kaspiPricingSetCabinetStatus(error.message || "Не удалось запустить проверку авторизации Kaspi.", "error");
    kaspiPricingRenderCabinetStatus();
  }
}

function kaspiPricingPushRequestPayload(confirm = false) {
  const maxItems = kaspiPricingPushLimitInput
    ? Number(kaspiPricingPushLimitInput.value || 200)
    : 200;
  const groupQuery = kaspiPricingCurrentQueries().groupQuery;
  return {
    groupQuery,
    searchQuery: "",
    maxItems,
    confirm,
  };
}

async function kaspiPricingPreviewPush() {
  const payload = kaspiPricingPushRequestPayload(false);
  if (!payload.groupQuery) {
    kaspiPricingSetPushStatus("Для отправки цен выберите группу товаров в фильтре.", "error");
    return;
  }
  if (kaspiPricingPushPreviewButton) {
    kaspiPricingPushPreviewButton.disabled = true;
  }
  kaspiPricingSetPushStatus("Готовлю предпросмотр цен для отправки...", "muted");
  try {
    const response = await kaspiPricingPostJson("/api/kaspi/pricing/push/preview", payload);
    kaspiPricingApplyPushPayload(response);
  } catch (error) {
    kaspiPricingSetPushStatus(error.message || "Не удалось подготовить предпросмотр отправки.", "error");
  } finally {
    if (kaspiPricingPushPreviewButton) {
      kaspiPricingPushPreviewButton.disabled = false;
    }
  }
}

async function kaspiPricingStartPush() {
  const payload = kaspiPricingPushRequestPayload(true);
  if (!payload.groupQuery) {
    kaspiPricingSetPushStatus("Для отправки цен выберите группу товаров в фильтре.", "error");
    return;
  }
  if (!kaspiPricingPushConfirmInput?.checked) {
    kaspiPricingSetPushStatus("Подтвердите отправку цен в кабинет Kaspi.", "error");
    return;
  }
  if (kaspiPricingPushStartButton) {
    kaspiPricingPushStartButton.disabled = true;
  }
  kaspiPricingSetPushStatus("Запускаю отправку цен через кабинет Kaspi...", "muted");
  try {
    const response = await kaspiPricingPostJson("/api/kaspi/pricing/push/start", payload);
    kaspiPricingApplyPushPayload(response);
  } catch (error) {
    kaspiPricingSetPushStatus(error.message || "Не удалось запустить отправку цен.", "error");
    kaspiPricingRenderPushStatus();
  }
}

async function kaspiPricingStartAutoCycle() {
  const queries = kaspiPricingCurrentQueries();
  if (!queries.groupQuery) {
    kaspiPricingSetAutoStatus("Для автоцикла выберите группу товаров в фильтре.", "error");
    return;
  }
  const intervalMinutes = kaspiPricingAutoIntervalInput
    ? Number(kaspiPricingAutoIntervalInput.value || 5)
    : 5;

  kaspiPricingAutoStartButton.disabled = true;
  kaspiPricingSetAutoStatus("Запускаю автоцикл Kaspi pricing...", "muted");
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/auto/start", {
      groupQuery: queries.groupQuery,
      intervalMinutes,
    });
    kaspiPricingApplyAutoPayload(payload);
  } catch (error) {
    kaspiPricingSetAutoStatus(error.message || "Не удалось запустить автоцикл.", "error");
    kaspiPricingRenderAutoStatus();
  }
}

async function kaspiPricingStopAutoCycle() {
  kaspiPricingAutoStopButton.disabled = true;
  kaspiPricingSetAutoStatus("Останавливаю автоцикл Kaspi pricing...", "muted");
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/auto/stop", {});
    kaspiPricingApplyAutoPayload(payload);
  } catch (error) {
    kaspiPricingSetAutoStatus(error.message || "Не удалось остановить автоцикл.", "error");
  } finally {
    kaspiPricingRenderAutoStatus();
  }
}

async function kaspiPricingRunAutoCycleNow() {
  const groupQuery = kaspiPricingCurrentQueries().groupQuery || kaspiPricingState.auto?.groupQuery || "";
  if (!groupQuery) {
    kaspiPricingSetAutoStatus("Для запуска сейчас выберите группу товаров.", "error");
    return;
  }

  kaspiPricingAutoRunNowButton.disabled = true;
  kaspiPricingSetAutoStatus("Запускаю проверку выбранной группы и обновление цен...", "muted");
  kaspiPricingStartProgress(
    "Автоцикл Kaspi",
    `Проверяю группу "${groupQuery}" и готовлю обновление цен.`,
  );
  try {
    const payload = await kaspiPricingPostJson("/api/kaspi/pricing/auto/run-now", { groupQuery });
    kaspiPricingApplyAutoPayload(payload);
    kaspiPricingFinishProgress(
      "Автоцикл Kaspi",
      `Проверено SKU: ${payload.lastCheckedCount || 0}. Изменений: ${payload.lastChangedCount || 0}. Отправлено: ${payload.lastPushedCount || 0}.`,
    );
    await kaspiPricingRefresh(false);
  } catch (error) {
    kaspiPricingFinishProgress("Автоцикл Kaspi", error.message || "Не удалось выполнить автоцикл.");
    kaspiPricingSetAutoStatus(error.message || "Не удалось выполнить автоцикл.", "error");
  } finally {
    kaspiPricingAutoRunNowButton.disabled = false;
    kaspiPricingRenderAutoStatus();
  }
}

function kaspiPricingOpenFeed() {
  window.open(kaspiPricingState.feedUrl || "/api/kaspi/pricing/feed.xml", "_blank", "noopener");
}

function kaspiPricingOpenCabinet() {
  window.open(kaspiPricingState.cabinet?.sellerUrl || "https://kaspi.kz/mc/#/products", "_blank", "noopener");
}

if (kaspiWaybillsTab) {
  kaspiWaybillsTab.addEventListener("click", () => kaspiSetSubmode("waybills"));
}
if (kaspiPricingTab) {
  kaspiPricingTab.addEventListener("click", () => kaspiSetSubmode("pricing"));
}
if (kaspiPricingImportButton) {
  kaspiPricingImportButton.addEventListener("click", kaspiPricingImport);
}
if (kaspiPricingRefreshButton) {
  kaspiPricingRefreshButton.addEventListener("click", () => kaspiPricingRefresh(true));
}
if (kaspiPricingSaveButton) {
  kaspiPricingSaveButton.addEventListener("click", kaspiPricingSave);
}
if (kaspiPricingGroupApplyButton) {
  kaspiPricingGroupApplyButton.addEventListener("click", kaspiPricingAssignGroupBySku);
}
if (kaspiPricingBulkApplyButton) {
  kaspiPricingBulkApplyButton.addEventListener("click", kaspiPricingApplyBulkRules);
}
if (kaspiPricingToggleResultsButton) {
  kaspiPricingToggleResultsButton.addEventListener("click", () => {
    kaspiPricingState.showResults = !kaspiPricingState.showResults;
    kaspiPricingRenderToggleButton();
    kaspiPricingRenderProducts();
  });
}
if (kaspiPricingRepriceButton) {
  kaspiPricingRepriceButton.addEventListener("click", kaspiPricingReprice);
}
if (kaspiPricingBuildFeedButton) {
  kaspiPricingBuildFeedButton.addEventListener("click", kaspiPricingBuildFeed);
}
if (kaspiPricingOpenFeedButton) {
  kaspiPricingOpenFeedButton.addEventListener("click", kaspiPricingOpenFeed);
}
if (kaspiPricingAutoStartButton) {
  kaspiPricingAutoStartButton.addEventListener("click", kaspiPricingStartAutoCycle);
}
if (kaspiPricingAutoStopButton) {
  kaspiPricingAutoStopButton.addEventListener("click", kaspiPricingStopAutoCycle);
}
if (kaspiPricingAutoRunNowButton) {
  kaspiPricingAutoRunNowButton.addEventListener("click", kaspiPricingRunAutoCycleNow);
}
if (kaspiPricingAutoRefreshButton) {
  kaspiPricingAutoRefreshButton.addEventListener("click", () => kaspiPricingFetchAutoStatus(true));
}
if (kaspiPricingCabinetAuthButton) {
  kaspiPricingCabinetAuthButton.addEventListener("click", kaspiPricingStartCabinetAuthorization);
}
if (kaspiPricingCabinetRefreshButton) {
  kaspiPricingCabinetRefreshButton.addEventListener("click", () => kaspiPricingFetchCabinetStatus(true));
}
if (kaspiPricingCabinetOpenButton) {
  kaspiPricingCabinetOpenButton.addEventListener("click", kaspiPricingOpenCabinet);
}
if (kaspiPricingPushPreviewButton) {
  kaspiPricingPushPreviewButton.addEventListener("click", kaspiPricingPreviewPush);
}
if (kaspiPricingPushStartButton) {
  kaspiPricingPushStartButton.addEventListener("click", kaspiPricingStartPush);
}
if (kaspiPricingPushRefreshButton) {
  kaspiPricingPushRefreshButton.addEventListener("click", () => kaspiPricingFetchPushStatus(true));
}

[kaspiPricingGroupFilterInput, kaspiPricingSearchInput].forEach((input) => {
  if (!input) {
    return;
  }
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      kaspiPricingRefresh(true);
    }
  });
});

window.addEventListener("wb:mode-change", (event) => {
  if (event.detail?.mode === "kaspi") {
    kaspiPricingRefresh(false);
    kaspiPricingFetchAutoStatus(false);
    kaspiPricingFetchCabinetStatus(false);
    kaspiPricingFetchPushStatus(false);
  }
});

kaspiSetSubmode("waybills");
kaspiPricingRenderCabinetStatus();
kaspiPricingRenderPushStatus();
if ((window.getWbAppMode && window.getWbAppMode()) === "kaspi") {
  kaspiPricingRefresh(false);
  kaspiPricingFetchAutoStatus(false);
  kaspiPricingFetchCabinetStatus(false);
  kaspiPricingFetchPushStatus(false);
}
