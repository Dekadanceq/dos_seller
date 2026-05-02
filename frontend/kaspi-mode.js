const kaspiStatus = document.querySelector("#kaspi-status");
const kaspiSummary = document.querySelector("#kaspi-summary");
const kaspiResults = document.querySelector("#kaspi-order-results");
const kaspiRefreshButton = document.querySelector("#kaspi-refresh-button");
const kaspiFormWaybillsButton = document.querySelector("#kaspi-form-waybills-button");
const kaspiPrintSelectedButton = document.querySelector("#kaspi-print-selected-button");
const kaspiPrintAllButton = document.querySelector("#kaspi-print-all-button");
const kaspiCityFilterInput = document.querySelector("#kaspi-city-filter-input");
const kaspiOrderFilterInput = document.querySelector("#kaspi-order-filter-input");
const kaspiProductFilterInput = document.querySelector("#kaspi-product-filter-input");
const kaspiStagePackagingButton = document.querySelector("#kaspi-stage-packaging");
const kaspiStageTransferButton = document.querySelector("#kaspi-stage-transfer");
const kaspiStageDeliveredButton = document.querySelector("#kaspi-stage-delivered");
const kaspiCountPackaging = document.querySelector("#kaspi-count-packaging");
const kaspiCountTransfer = document.querySelector("#kaspi-count-transfer");
const kaspiCountDelivered = document.querySelector("#kaspi-count-delivered");
const kaspiActiveStageLabel = document.querySelector("#kaspi-active-stage-label");

const kaspiState = {
  stage: "packaging",
  stageLabel: "Упаковка",
  cityQuery: "",
  orderQuery: "",
  productQuery: "",
  counts: {
    packaging: 0,
    transfer: 0,
    delivered: 0,
  },
  items: [],
  selectedOrderIds: new Set(),
  numberOfSpaceByOrderId: {},
};

function kaspiPostJson(path, payload) {
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  }).then(async (response) => {
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.message || "Kaspi запрос завершился ошибкой.");
    }
    return data;
  }).catch((error) => {
    const message = String(error?.message || "");
    if (message === "Failed to fetch") {
      throw new Error("Не удалось подключиться к локальному серверу DOS Seller или API Kaspi.");
    }
    throw error;
  });
}

async function kaspiPostPdf(path, payload) {
  let response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (error) {
    const message = String(error?.message || "");
    if (message === "Failed to fetch") {
      throw new Error("Не удалось подключиться к локальному серверу DOS Seller или API Kaspi.");
    }
    throw error;
  }

  if (!response.ok) {
    let message = "Kaspi запрос завершился ошибкой.";
    try {
      const data = await response.json();
      message = data.message || message;
    } catch (_error) {
      message = response.statusText || message;
    }
    throw new Error(message);
  }

  return response.blob();
}

function kaspiSetStatus(message, kind = "muted") {
  if (!kaspiStatus) {
    return;
  }
  kaspiStatus.textContent = message;
  kaspiStatus.className = `status-box ${kind}`;
}

function kaspiSetSummary(message, kind = "muted") {
  if (!kaspiSummary) {
    return;
  }
  kaspiSummary.textContent = message;
  kaspiSummary.className = `status-box ${kind}`;
}

function kaspiStageButtons() {
  return {
    packaging: kaspiStagePackagingButton,
    transfer: kaspiStageTransferButton,
    delivered: kaspiStageDeliveredButton,
  };
}

function kaspiApplyStageButtonState() {
  Object.entries(kaspiStageButtons()).forEach(([stage, button]) => {
    if (!button) {
      return;
    }
    button.className = kaspiState.stage === stage ? "mode-pill active" : "mode-pill ghost";
  });
}

function kaspiFormatPrice(value) {
  const numeric = Number(value || 0);
  return `${numeric.toLocaleString("ru-RU")} ₸`;
}

function kaspiFormatPhone(value) {
  const phone = String(value || "").trim();
  return phone || "недоступен через API";
}

function kaspiGetOrderSpace(order) {
  const cached = Number(kaspiState.numberOfSpaceByOrderId[order.orderId] || 0);
  if (cached > 0) {
    return cached;
  }
  const current = Number(order.numberOfSpace || 1);
  return current > 0 ? current : 1;
}

function kaspiApplyPayload(payload) {
  kaspiState.stage = payload.stage || "packaging";
  kaspiState.stageLabel = payload.stageLabel || "-";
  kaspiState.cityQuery = payload.cityQuery || "";
  kaspiState.orderQuery = payload.orderQuery || "";
  kaspiState.counts = payload.counts || { packaging: 0, transfer: 0, delivered: 0 };
  kaspiState.items = Array.isArray(payload.items) ? payload.items : [];
  kaspiState.productQuery = payload.productQuery || "";

  const visibleIds = new Set(kaspiState.items.map((item) => item.orderId));
  kaspiState.selectedOrderIds = new Set(
    Array.from(kaspiState.selectedOrderIds).filter((orderId) => visibleIds.has(orderId)),
  );

  kaspiCountPackaging.textContent = String(kaspiState.counts.packaging || 0);
  kaspiCountTransfer.textContent = String(kaspiState.counts.transfer || 0);
  kaspiCountDelivered.textContent = String(kaspiState.counts.delivered || 0);
  kaspiActiveStageLabel.textContent = kaspiState.stageLabel;
  if (kaspiCityFilterInput) {
    kaspiCityFilterInput.value = kaspiState.cityQuery;
  }
  if (kaspiOrderFilterInput) {
    kaspiOrderFilterInput.value = kaspiState.orderQuery;
  }
  kaspiProductFilterInput.value = kaspiState.productQuery;
  kaspiApplyStageButtonState();
  kaspiRenderOrders();
}

function kaspiBuildSummary() {
  const filters = [];
  if (kaspiState.cityQuery) {
    filters.push(`город: ${kaspiState.cityQuery}`);
  }
  if (kaspiState.orderQuery) {
    filters.push(`заказ: ${kaspiState.orderQuery}`);
  }
  if (kaspiState.productQuery) {
    filters.push(`товар: ${kaspiState.productQuery}`);
  }
  return [
    `Стадия: ${kaspiState.stageLabel}`,
    `Найдено заказов: ${kaspiState.items.length}`,
    `Фильтры: ${filters.length ? filters.join(", ") : "без фильтра"}`,
  ].join(" | ");
}

function kaspiRenderOrders() {
  if (!kaspiResults) {
    return;
  }
  kaspiResults.replaceChildren();

  if (!kaspiState.items.length) {
    const empty = document.createElement("div");
    empty.className = "empty-box";
    empty.textContent = "По текущим условиям заказов нет.";
    kaspiResults.append(empty);
    kaspiSetSummary(kaspiBuildSummary(), "muted");
    return;
  }

  kaspiState.items.forEach((item) => {
    const card = document.createElement("article");
    card.className = "kaspi-order-card";

    const head = document.createElement("div");
    head.className = "auto-item-head";

    const titleWrap = document.createElement("div");
    titleWrap.className = "kaspi-order-headline";

    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = kaspiState.selectedOrderIds.has(item.orderId);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) {
        kaspiState.selectedOrderIds.add(item.orderId);
      } else {
        kaspiState.selectedOrderIds.delete(item.orderId);
      }
    });
    titleWrap.append(checkbox);

    const title = document.createElement("strong");
    title.textContent = `Заказ ${item.orderCode || item.orderId}`;
    titleWrap.append(title);
    head.append(titleWrap);

    const badge = document.createElement("span");
    badge.className = `badge ${item.waybillUrl ? "done" : "active"}`;
    badge.textContent = item.waybillNumber || kaspiState.stageLabel;
    head.append(badge);
    card.append(head);

    const meta = document.createElement("div");
    meta.className = "meta-grid compact";
    meta.innerHTML = [
      `<p><strong>Телефон:</strong> ${kaspiFormatPhone(item.phone)}</p>`,
      `<p><strong>Город:</strong> ${item.city || "-"}</p>`,
      `<p><strong>Доставка:</strong> ${item.deliveryMethod || "-"}</p>`,
      `<p><strong>Цена:</strong> ${kaspiFormatPrice(item.price)}</p>`,
    ].join("");
    card.append(meta);

    const products = document.createElement("div");
    products.className = "status-box muted";
    products.innerHTML = `<strong>Товары:</strong> ${item.productSummary || "-"}`;
    card.append(products);

    const spaceRow = document.createElement("div");
    spaceRow.className = "kaspi-space-row";
    const spaceLabel = document.createElement("label");
    spaceLabel.className = "field";
    spaceLabel.innerHTML = `<span>Количество мест</span>`;
    const spaceInput = document.createElement("input");
    spaceInput.type = "number";
    spaceInput.min = "1";
    spaceInput.step = "1";
    spaceInput.value = String(kaspiGetOrderSpace(item));
    spaceInput.addEventListener("input", () => {
      const parsed = Number(spaceInput.value || 1);
      kaspiState.numberOfSpaceByOrderId[item.orderId] = parsed > 0 ? parsed : 1;
    });
    spaceLabel.append(spaceInput);
    spaceRow.append(spaceLabel);
    card.append(spaceRow);

    const actions = document.createElement("div");
    actions.className = "action-row";

    if (kaspiState.stage === "packaging") {
      const formButton = document.createElement("button");
      formButton.type = "button";
      formButton.className = "ghost";
      formButton.textContent = "Сформировать";
      formButton.addEventListener("click", async () => {
        await kaspiFormWaybills([{ orderId: item.orderId, numberOfSpace: kaspiGetOrderSpace(item) }], true);
      });
      actions.append(formButton);
    }

    if (item.waybillUrl) {
      const printButton = document.createElement("button");
      printButton.type = "button";
      printButton.className = "ghost";
      printButton.textContent = "Печать";
      printButton.addEventListener("click", () => {
        kaspiOpenPrintWindow([item]);
      });
      actions.append(printButton);
    }

    card.append(actions);
    kaspiResults.append(card);
  });

  kaspiSetSummary(kaspiBuildSummary(), "success");
}

async function kaspiRefreshOrders(showSuccess = true) {
  kaspiRefreshButton.disabled = true;
  kaspiSetStatus("Загружаю заказы Kaspi...", "muted");
  const productQuery = kaspiProductFilterInput.value.trim();
  try {
    const payload = await kaspiPostJson("/api/kaspi/waybills/orders", {
      stage: kaspiState.stage,
      cityQuery: kaspiCityFilterInput ? kaspiCityFilterInput.value.trim() : "",
      orderQuery: kaspiOrderFilterInput ? kaspiOrderFilterInput.value.trim() : "",
      productQuery,
      includeProducts: Boolean(productQuery),
    });
    kaspiApplyPayload(payload);
    if (showSuccess) {
      kaspiSetStatus("Заказы Kaspi обновлены.", "success");
    }
  } catch (error) {
    kaspiSetStatus(error.message || "Не удалось загрузить заказы Kaspi.", "error");
  } finally {
    kaspiRefreshButton.disabled = false;
  }
}

function kaspiCollectSelectedWaybillItems() {
  return kaspiState.items.filter(
    (item) => kaspiState.selectedOrderIds.has(item.orderId) && item.waybillUrl,
  );
}

async function kaspiFormWaybills(orderUpdates, switchToTransfer = false) {
  if (!orderUpdates.length) {
    kaspiSetStatus("Выберите хотя бы один заказ для формирования накладных.", "error");
    return;
  }
  kaspiFormWaybillsButton.disabled = true;
  kaspiSetStatus("Формирую накладные Kaspi...", "muted");
  try {
    const result = await kaspiPostJson("/api/kaspi/waybills/form", { orderUpdates });
    const errorCount = (result.results || []).filter((item) => item.status === "error").length;
    kaspiSetStatus(
      errorCount
        ? `Сформировано: ${result.assembledCount}. Ошибок: ${errorCount}.`
        : `Накладные сформированы: ${result.assembledCount}.`,
      errorCount ? "error" : "success",
    );
    if (switchToTransfer && result.assembledCount > 0) {
      kaspiState.stage = "transfer";
    }
    await kaspiRefreshOrders(false);
  } catch (error) {
    kaspiSetStatus(error.message || "Не удалось сформировать накладные.", "error");
  } finally {
    kaspiFormWaybillsButton.disabled = false;
  }
}

const kaspiPrintObjectUrls = [];

function kaspiBuildWaybillFileUrl(waybillUrl) {
  return `/api/kaspi/waybills/file?url=${encodeURIComponent(waybillUrl)}`;
}

function kaspiWritePrintPopup(popup, message, kind = "muted") {
  popup.document.open();
  popup.document.write(`
    <!doctype html>
    <html lang="ru">
      <head>
        <meta charset="utf-8">
        <title>Kaspi waybills</title>
        <style>
          body { font-family: Aptos, Segoe UI, sans-serif; margin: 0; padding: 24px; background: #10141f; color: #e7eefc; }
          .box { max-width: 720px; margin: 48px auto; border: 1px solid rgba(231, 238, 252, 0.16); border-radius: 12px; padding: 20px; background: #151b29; }
          .box strong { display: block; margin-bottom: 8px; font-size: 18px; }
          .box p { margin: 0; color: #aab7cf; line-height: 1.45; }
          .box.error { border-color: rgba(255, 143, 134, 0.42); }
          .box.error strong { color: #ffb0a9; }
        </style>
      </head>
      <body>
        <div class="box ${kind === "error" ? "error" : ""}">
          <strong>${kind === "error" ? "Не удалось подготовить PDF" : "Готовлю PDF накладных"}</strong>
          <p id="kaspi-print-message"></p>
        </div>
      </body>
    </html>
  `);
  popup.document.close();
  const messageNode = popup.document.querySelector("#kaspi-print-message");
  if (messageNode) {
    messageNode.textContent = message;
  }
}

async function kaspiOpenPrintWindow(items) {
  if (!items.length) {
    kaspiSetStatus("Нет накладных для печати.", "error");
    return;
  }
  const waybillUrls = items
    .map((item) => String(item.waybillUrl || "").trim())
    .filter(Boolean);
  if (!waybillUrls.length) {
    kaspiSetStatus("У выбранных заказов нет ссылок на накладные.", "error");
    return;
  }

  if (waybillUrls.length === 1) {
    const popup = window.open(kaspiBuildWaybillFileUrl(waybillUrls[0]), "_blank");
    if (!popup) {
      kaspiSetStatus("Браузер заблокировал окно печати. Разрешите pop-up для этого сайта.", "error");
      return;
    }
    kaspiSetStatus("Накладная открыта для печати.", "success");
    return;
  }

  const popup = window.open("", "_blank");
  if (!popup) {
    kaspiSetStatus("Браузер заблокировал окно печати. Разрешите pop-up для этого сайта.", "error");
    return;
  }
  kaspiWritePrintPopup(popup, `Скачиваю и объединяю накладные: ${waybillUrls.length}.`);
  kaspiSetStatus(`Готовлю единый PDF накладных: ${waybillUrls.length}...`, "muted");

  try {
    const pdfBlob = await kaspiPostPdf("/api/kaspi/waybills/merge", { waybillUrls });
    const objectUrl = URL.createObjectURL(pdfBlob);
    kaspiPrintObjectUrls.push(objectUrl);
    popup.location.href = objectUrl;
    kaspiSetStatus(`Единый PDF накладных готов: ${waybillUrls.length}.`, "success");
  } catch (error) {
    const message = error.message || "Не удалось подготовить PDF накладных.";
    kaspiWritePrintPopup(popup, message, "error");
    kaspiSetStatus(message, "error");
  }
}

function kaspiSelectedFormUpdates() {
  return kaspiState.items
    .filter((item) => kaspiState.selectedOrderIds.has(item.orderId))
    .map((item) => ({
      orderId: item.orderId,
      numberOfSpace: kaspiGetOrderSpace(item),
    }));
}

if (kaspiRefreshButton) {
  kaspiRefreshButton.addEventListener("click", () => kaspiRefreshOrders(true));
}

if (kaspiFormWaybillsButton) {
  kaspiFormWaybillsButton.addEventListener("click", async () => {
    await kaspiFormWaybills(kaspiSelectedFormUpdates(), true);
  });
}

if (kaspiPrintSelectedButton) {
  kaspiPrintSelectedButton.addEventListener("click", () => {
    kaspiOpenPrintWindow(kaspiCollectSelectedWaybillItems());
  });
}

if (kaspiPrintAllButton) {
  kaspiPrintAllButton.addEventListener("click", () => {
    kaspiOpenPrintWindow(kaspiState.items.filter((item) => item.waybillUrl));
  });
}

[
  kaspiCityFilterInput,
  kaspiOrderFilterInput,
  kaspiProductFilterInput,
].forEach((input) => {
  if (!input) {
    return;
  }
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      kaspiRefreshOrders(true);
    }
  });
});

[
  ["packaging", kaspiStagePackagingButton],
  ["transfer", kaspiStageTransferButton],
  ["delivered", kaspiStageDeliveredButton],
].forEach(([stage, button]) => {
  if (!button) {
    return;
  }
  button.addEventListener("click", () => {
    kaspiState.stage = stage;
    kaspiRefreshOrders(true);
  });
});

window.addEventListener("wb:mode-change", (event) => {
  if (event.detail?.mode === "kaspi") {
    kaspiRefreshOrders(false);
  }
});

if ((window.getWbAppMode && window.getWbAppMode()) === "kaspi") {
  kaspiRefreshOrders(false);
}
