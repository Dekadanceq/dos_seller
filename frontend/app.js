const manualModeButton = document.querySelector("#manual-mode-button");
const autoModeButton = document.querySelector("#auto-mode-button");
const designModeButton = document.querySelector("#design-mode-button");
const kaspiModeButton = document.querySelector("#kaspi-mode-button");
const manualModePanel = document.querySelector("#manual-mode-panel");
const autoModePanel = document.querySelector("#auto-mode-panel");
const designModePanel = document.querySelector("#design-mode-panel");
const kaspiModePanel = document.querySelector("#kaspi-mode-panel");
const lookupForm = document.querySelector("#lookup-form");
const lookupButton = document.querySelector("#lookup-button");
const urlInput = document.querySelector("#url-input");
const globalStatus = document.querySelector("#global-status");
const progressSteps = document.querySelector("#progress-steps");
const workflowRoot = document.querySelector("#workflow-root");

const stageCharacteristics = document.querySelector("#stage-characteristics");
const stageText = document.querySelector("#stage-text");
const stagePhotos = document.querySelector("#stage-photos");
const stagePublish = document.querySelector("#stage-publish");

const sourceBadge = document.querySelector("#source-badge");
const characteristicsBadge = document.querySelector("#characteristics-badge");
const textBadge = document.querySelector("#text-badge");
const photosBadge = document.querySelector("#photos-badge");
const publishBadge = document.querySelector("#publish-badge");

const sourceEmpty = document.querySelector("#source-empty");
const sourceContent = document.querySelector("#source-content");
const sourceMainImage = document.querySelector("#source-main-image");
const sourcePhotoGrid = document.querySelector("#source-photo-grid");
const sourceTitleValue = document.querySelector("#source-title-value");
const sourceBrandValue = document.querySelector("#source-brand-value");
const sourceSupplierValue = document.querySelector("#source-supplier-value");
const sourceSubjectValue = document.querySelector("#source-subject-value");
const sourcePhotoCountValue = document.querySelector("#source-photo-count-value");
const sourceCharacteristicsCountValue = document.querySelector("#source-characteristics-count-value");
const sourceDescriptionView = document.querySelector("#source-description-view");
const sourceConfirmButton = document.querySelector("#source-confirm-button");
const sourceRejectButton = document.querySelector("#source-reject-button");

const characteristicsList = document.querySelector("#characteristics-list");
const characteristicsStatus = document.querySelector("#characteristics-status");
const characteristicsConfirmButton = document.querySelector("#characteristics-confirm-button");

const sourceDescriptionReference = document.querySelector("#source-description-reference");
const generatedTitleInput = document.querySelector("#generated-title-input");
const generatedDescriptionInput = document.querySelector("#generated-description-input");
const generatedTextModel = document.querySelector("#generated-text-model");
const generatedTextState = document.querySelector("#generated-text-state");
const generatedTextNotes = document.querySelector("#generated-text-notes");
const textStatus = document.querySelector("#text-status");
const textGenerateButton = document.querySelector("#text-generate-button");
const textConfirmButton = document.querySelector("#text-confirm-button");

const allSourcePhotoGrid = document.querySelector("#all-source-photo-grid");
const selectedSourcePhotoLabel = document.querySelector("#selected-source-photo-label");
const selectedSlotLabel = document.querySelector("#selected-slot-label");
const targetSlotSelect = document.querySelector("#target-slot-select");
const photoPromptInput = document.querySelector("#photo-prompt-input");
const photosStatus = document.querySelector("#photos-status");
const photosGenerateBatchButton = document.querySelector("#photos-generate-batch-button");
const photosGenerateSelectedButton = document.querySelector("#photos-generate-selected-button");
const photosConfirmButton = document.querySelector("#photos-confirm-button");
const generatedSlots = document.querySelector("#generated-slots");

const priceInput = document.querySelector("#price-input");
const lengthInput = document.querySelector("#length-input");
const widthInput = document.querySelector("#width-input");
const heightInput = document.querySelector("#height-input");
const weightInput = document.querySelector("#weight-input");
const draftStatus = document.querySelector("#draft-status");
const draftRefreshButton = document.querySelector("#draft-refresh-button");
const publishButton = document.querySelector("#publish-button");
const publishResultEmpty = document.querySelector("#publish-result-empty");
const publishResult = document.querySelector("#publish-result");
const publishStatusValue = document.querySelector("#publish-status-value");
const publishCardIdValue = document.querySelector("#publish-card-id-value");
const publishVendorCodeValue = document.querySelector("#publish-vendor-code-value");
const publishMediaCountValue = document.querySelector("#publish-media-count-value");
const publishMessageValue = document.querySelector("#publish-message-value");
const publishWarningsList = document.querySelector("#publish-warnings-list");
const publishErrorsList = document.querySelector("#publish-errors-list");

const exampleUrl = "https://global.wildberries.ru/catalog/221973010/detail.aspx";

const STAGES = [
  { key: "source", label: "Карточка" },
  { key: "characteristics", label: "Характеристики" },
  { key: "text", label: "Описание" },
  { key: "photos", label: "Фото" },
  { key: "publish", label: "WB" },
];

const badgeMap = {
  source: sourceBadge,
  characteristics: characteristicsBadge,
  text: textBadge,
  photos: photosBadge,
  publish: publishBadge,
};

const state = {
  uiMode: "manual",
  sourceBundle: null,
  sourceConfirmed: false,
  selectedSourcePreviewIndex: 1,
  characteristics: [],
  characteristicsConfirmed: false,
  draftBundle: null,
  textResult: null,
  textConfirmed: false,
  selectedSourcePhotoIndex: 1,
  selectedTargetSlot: 1,
  photoSlots: [null, null, null, null],
  photosConfirmed: false,
  publishedResult: null,
};

function setModeButtonState(activeMode) {
  manualModeButton.className = activeMode === "manual" ? "mode-pill active" : "mode-pill ghost";
  autoModeButton.className = activeMode === "auto" ? "mode-pill active" : "mode-pill ghost";
  if (designModeButton) {
    designModeButton.className = activeMode === "design" ? "mode-pill active" : "mode-pill ghost";
  }
  if (kaspiModeButton) {
    kaspiModeButton.className = activeMode === "kaspi" ? "mode-pill active" : "mode-pill ghost";
  }
}

function applyModeVisibility() {
  const isManualMode = state.uiMode === "manual";
  const isAutoMode = state.uiMode === "auto";
  const isDesignMode = state.uiMode === "design";
  const isKaspiMode = state.uiMode === "kaspi";
  manualModePanel.classList.toggle("hidden", !isManualMode);
  autoModePanel.classList.toggle("hidden", !isAutoMode);
  if (designModePanel) {
    designModePanel.classList.toggle("hidden", !isDesignMode);
  }
  if (kaspiModePanel) {
    kaspiModePanel.classList.toggle("hidden", !isKaspiMode);
  }
  toggleWorkflow(isManualMode && Boolean(state.sourceBundle));
  setModeButtonState(state.uiMode);
}

function setAppMode(mode) {
  state.uiMode =
    mode === "auto" ? "auto" : mode === "kaspi" ? "kaspi" : mode === "design" ? "design" : "manual";
  applyModeVisibility();
  renderAll();
  window.dispatchEvent(new CustomEvent("wb:mode-change", { detail: { mode: state.uiMode } }));
}

function setGlobalStatus(message, kind = "muted") {
  globalStatus.textContent = message;
  globalStatus.className = `status-box ${kind}`;
}

function setStatusBox(element, message, kind = "muted") {
  element.textContent = message;
  element.className = `status-box ${kind}`;
}

function setBadge(stageKey, status, text) {
  const badge = badgeMap[stageKey];
  if (!badge) {
    return;
  }
  badge.className = `badge ${status}`;
  badge.textContent = text;
}

function buildProgressState() {
  return {
    source: state.sourceBundle ? (state.sourceConfirmed ? "done" : "active") : "idle",
    characteristics: state.sourceConfirmed
      ? state.characteristicsConfirmed
        ? "done"
        : "active"
      : "idle",
    text: state.characteristicsConfirmed ? (state.textConfirmed ? "done" : "active") : "idle",
    photos: state.textConfirmed ? (state.photosConfirmed ? "done" : "active") : "idle",
    publish: state.photosConfirmed ? (state.publishedResult ? "done" : "active") : "idle",
  };
}

function renderProgress() {
  const progressState = buildProgressState();
  progressSteps.replaceChildren();

  STAGES.forEach((stage, index) => {
    const pill = document.createElement("div");
    pill.className = `progress-pill ${progressState[stage.key] || "idle"}`;
    pill.textContent = `${index + 1}. ${stage.label}`;
    progressSteps.append(pill);
  });
}

function toggleWorkflow(visible) {
  workflowRoot.classList.toggle("hidden", !visible);
}

function resetDownstreamFromSource() {
  state.characteristics = [];
  state.characteristicsConfirmed = false;
  state.draftBundle = null;
  state.textResult = null;
  state.textConfirmed = false;
  state.selectedSourcePhotoIndex = 1;
  state.selectedTargetSlot = 1;
  state.photoSlots = [null, null, null, null];
  state.photosConfirmed = false;
  state.publishedResult = null;
}

function resetWorkflow(preserveLink = true) {
  const preserved = preserveLink ? urlInput.value : "";
  state.sourceBundle = null;
  state.sourceConfirmed = false;
  state.selectedSourcePreviewIndex = 1;
  resetDownstreamFromSource();
  if (!preserveLink) {
    urlInput.value = "";
  } else {
    urlInput.value = preserved;
  }
  renderAll();
}

function renderList(root, items) {
  root.replaceChildren();
  (items || []).forEach((item) => {
    const li = document.createElement("li");
    li.textContent = item;
    root.append(li);
  });
}

async function postJson(path, payload) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.message || "Запрос завершился ошибкой.");
  }
  return data;
}

function serializeCharacteristics() {
  return state.characteristics
    .map((item) => {
      const prefix = item.group ? `[${item.group}] ` : "";
      return `${prefix}${item.name}: ${item.value}`;
    })
    .join("\n");
}

function collectOverrides() {
  return {
    price: priceInput.value,
    length: lengthInput.value,
    width: widthInput.value,
    height: heightInput.value,
    weightBrutto: weightInput.value,
  };
}

function getImagePreviewSrc(item) {
  if (!item) {
    return "";
  }
  if (item.imageUrl) {
    return item.imageUrl;
  }
  if (item.data && item.mimeType) {
    return `data:${item.mimeType};base64,${item.data}`;
  }
  return "";
}

function normalizePhotoItem(item) {
  if (!item) {
    return null;
  }
  return {
    status: item.status || "generated",
    model: item.model || "-",
    notes: Array.isArray(item.notes) ? item.notes : [],
    mimeType: item.mimeType || "image/png",
    data: item.data || "",
    imageUrl: item.imageUrl || "",
    sourcePhoto: item.sourcePhoto || {},
    sourceNmId: item.sourceNmId || state.sourceBundle?.source?.nmId || null,
  };
}

function buildGeneratedImageBatch() {
  const items = state.photoSlots
    .filter(Boolean)
    .map((item, index) => ({
      ...item,
      photoIndex: index + 1,
    }));

  const generatedCount = items.filter((item) => item.status === "generated").length;
  const fallbackCount = items.length - generatedCount;
  const status =
    generatedCount === items.length
      ? "generated"
      : generatedCount === 0
      ? "fallback"
      : "partial";

  return {
    status,
    model: items.find((item) => item.model && item.model !== "source-image-fallback")?.model || items[0]?.model || "-",
    generatedCount,
    fallbackCount,
    totalCount: items.length,
    items,
    selectedSourcePhotoUrls: items.map((item) => item.sourcePhoto?.url || ""),
    sourceNmId: state.sourceBundle?.source?.nmId || null,
  };
}

function countGeneratedPhotoSlots() {
  return state.photoSlots.filter((item) => item && item.status === "generated" && item.model !== "source-image-fallback").length;
}

function getPhotoPublishBlockers() {
  const blockers = [];
  for (let index = 0; index < 4; index += 1) {
    const item = state.photoSlots[index];
    const slotNumber = index + 1;
    if (!item) {
      blockers.push(`Слот ${slotNumber} пустой. Для публикации нужно 4 AI-фото.`);
      continue;
    }
    if (item.status !== "generated" || item.model === "source-image-fallback") {
      blockers.push(`Слот ${slotNumber} не прошел AI-редизайн. Перегенерируйте этот кадр.`);
      continue;
    }
    if (!item.data || !item.mimeType || !item.sourcePhoto?.url) {
      blockers.push(`Слот ${slotNumber} неполный. Перегенерируйте этот кадр перед публикацией.`);
    }
  }
  return blockers;
}

function clearPublishResult() {
  state.publishedResult = null;
}

function invalidateFromCharacteristics(message = "Характеристики изменены. Описание, фото и итоговую публикацию нужно пересобрать.") {
  if (!state.sourceBundle) {
    return;
  }
  state.characteristicsConfirmed = false;
  state.draftBundle = null;
  state.textResult = null;
  state.textConfirmed = false;
  state.photoSlots = [null, null, null, null];
  state.photosConfirmed = false;
  clearPublishResult();
  setGlobalStatus(message, "muted");
  renderAll();
}

function invalidateFromText(message = "Описание изменено. Фото и публикацию нужно подтвердить заново.") {
  state.textConfirmed = false;
  state.photoSlots = [null, null, null, null];
  state.photosConfirmed = false;
  clearPublishResult();
  setGlobalStatus(message, "muted");
  renderAll();
}

function invalidateFromPhotos(message = "Фото изменены. Перед публикацией подтвердите их заново.") {
  state.photosConfirmed = false;
  clearPublishResult();
  setGlobalStatus(message, "muted");
  renderAll();
}

function renderSourcePhotos(root, photos, activeIndex, onClick) {
  root.replaceChildren();
  photos.forEach((url, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `photo-thumb ${activeIndex === index + 1 ? "active" : ""}`;
    button.addEventListener("click", () => onClick(index + 1));

    const image = document.createElement("img");
    image.src = url;
    image.alt = `Фото ${index + 1}`;
    button.append(image);
    root.append(button);
  });
}

function renderSourceStage() {
  sourceConfirmButton.disabled = !state.sourceBundle;
  sourceRejectButton.disabled = !state.sourceBundle;
  if (!state.sourceBundle) {
    sourceEmpty.classList.remove("hidden");
    sourceContent.classList.add("hidden");
    setBadge("source", "idle", "ожидание");
    return;
  }

  const source = state.sourceBundle.source;
  const activePreview = source.photos[state.selectedSourcePreviewIndex - 1] || source.photos[0] || "";

  sourceEmpty.classList.add("hidden");
  sourceContent.classList.remove("hidden");
  sourceMainImage.src = activePreview;
  sourceTitleValue.textContent = source.title || "-";
  sourceBrandValue.textContent = source.brand || "-";
  sourceSupplierValue.textContent = source.supplier || "-";
  sourceSubjectValue.textContent = `${source.subjectName || "-"} (${source.subjectId || "-"})`;
  sourcePhotoCountValue.textContent = String(source.photoCount ?? "-");
  sourceCharacteristicsCountValue.textContent = String(source.characteristicsCount ?? "-");
  sourceDescriptionView.value = source.description || "";

  renderSourcePhotos(sourcePhotoGrid, source.photos || [], state.selectedSourcePreviewIndex, (index) => {
    state.selectedSourcePreviewIndex = index;
    renderSourceStage();
  });

  setBadge("source", state.sourceConfirmed ? "done" : "active", state.sourceConfirmed ? "подтверждено" : "нужна проверка");
}

function renderCharacteristicsStage() {
  stageCharacteristics.classList.toggle("hidden", !state.sourceConfirmed);
  characteristicsConfirmButton.disabled = !state.sourceConfirmed || !state.characteristics.length;
  if (!state.sourceConfirmed) {
    setBadge("characteristics", "idle", "ожидание");
    return;
  }

  characteristicsList.replaceChildren();
  state.characteristics.forEach((item, index) => {
    const row = document.createElement("article");
    row.className = "characteristic-row";

    const label = document.createElement("label");
    label.textContent = item.name;
    row.append(label);

    if (item.group) {
      const group = document.createElement("div");
      group.className = "characteristic-group";
      group.textContent = item.group;
      row.append(group);
    }

    const useTextarea = item.value.length > 100 || item.value.includes(";") || item.value.includes("\n");
    const input = useTextarea ? document.createElement("textarea") : document.createElement("input");
    input.value = item.value;
    input.dataset.characteristicIndex = String(index);
    if (useTextarea) {
      input.rows = Math.min(6, Math.max(2, Math.ceil(item.value.length / 80)));
    } else {
      input.type = "text";
    }
    input.addEventListener("input", () => {
      const targetIndex = Number(input.dataset.characteristicIndex);
      state.characteristics[targetIndex].value = input.value;
      if (state.characteristicsConfirmed || state.textResult || state.photosConfirmed || state.photoSlots.some(Boolean)) {
        invalidateFromCharacteristics();
      }
    });
    row.append(input);
    characteristicsList.append(row);
  });

  const statusMessage = state.characteristicsConfirmed
    ? "Характеристики подтверждены. Следующий шаг: сгенерировать описание."
    : "Проверьте значения и подтвердите шаг.";
  setStatusBox(characteristicsStatus, statusMessage, state.characteristicsConfirmed ? "success" : "muted");
  setBadge(
    "characteristics",
    state.characteristicsConfirmed ? "done" : "active",
    state.characteristicsConfirmed ? "подтверждено" : "нужна проверка",
  );
}

function renderTextStage() {
  stageText.classList.toggle("hidden", !state.characteristicsConfirmed);
  textGenerateButton.disabled = !state.characteristicsConfirmed;
  textConfirmButton.disabled = !state.textResult;
  if (!state.characteristicsConfirmed) {
    setBadge("text", "idle", "ожидание");
    return;
  }

  const source = state.sourceBundle?.source || {};
  sourceDescriptionReference.value = source.description || "";

  if (state.textResult) {
    generatedTitleInput.value = state.textResult.title || "";
    generatedDescriptionInput.value = state.textResult.description || "";
    generatedTextModel.textContent = state.textResult.model || "-";
    generatedTextState.textContent = state.textResult.status || "-";
    renderList(generatedTextNotes, state.textResult.notes || []);
  } else {
    generatedTitleInput.value = "";
    generatedDescriptionInput.value = "";
    generatedTextModel.textContent = "-";
    generatedTextState.textContent = "-";
    generatedTextNotes.replaceChildren();
  }

  generatedTitleInput.oninput = () => {
    if (!state.textResult) {
      return;
    }
    state.textResult.title = generatedTitleInput.value;
    if (state.textConfirmed || state.photosConfirmed || state.photoSlots.some(Boolean)) {
      invalidateFromText();
    }
  };

  generatedDescriptionInput.oninput = () => {
    if (!state.textResult) {
      return;
    }
    state.textResult.description = generatedDescriptionInput.value;
    if (state.textConfirmed || state.photosConfirmed || state.photoSlots.some(Boolean)) {
      invalidateFromText();
    }
  };

  const kind = state.textConfirmed ? "success" : "muted";
  const message = state.textConfirmed
    ? "Описание подтверждено. Следующий шаг: собрать фото."
    : state.textResult
    ? "Проверьте название и описание, затем подтвердите шаг."
    : "Нажмите «Сгенерировать описание», чтобы получить переписанный текст.";
  setStatusBox(textStatus, message, kind);
  setBadge(
    "text",
    state.textConfirmed ? "done" : "active",
    state.textConfirmed ? "подтверждено" : state.textResult ? "проверьте" : "ожидание",
  );
}

function renderPhotoSlots() {
  generatedSlots.replaceChildren();

  for (let index = 0; index < 4; index += 1) {
    const slotCard = document.createElement("article");
    slotCard.className = `slot-card ${state.selectedTargetSlot === index + 1 ? "active" : ""}`;

    const slotTitle = document.createElement("strong");
    slotTitle.textContent = `Слот ${index + 1}`;
    slotCard.append(slotTitle);

    const item = state.photoSlots[index];
    const previewSrc = getImagePreviewSrc(item);
    if (previewSrc) {
      const image = document.createElement("img");
      image.className = "slot-image";
      image.alt = `Слот ${index + 1}`;
      image.src = previewSrc;
      slotCard.append(image);
    } else {
      const placeholder = document.createElement("div");
      placeholder.className = "slot-placeholder";
      placeholder.textContent = "Пустой слот";
      slotCard.append(placeholder);
    }

    const meta = document.createElement("div");
    meta.className = "slot-meta";
    meta.textContent = item
      ? `Источник: фото ${item.sourcePhoto?.index || "-"} | Статус: ${item.status || "-"}`
      : "Пока пусто. Выберите слот и сгенерируйте фото.";
    slotCard.append(meta);

    const actions = document.createElement("div");
    actions.className = "slot-actions";

    const selectButton = document.createElement("button");
    selectButton.type = "button";
    selectButton.className = "ghost";
    selectButton.textContent = "Выбрать слот";
    selectButton.addEventListener("click", () => {
      state.selectedTargetSlot = index + 1;
      renderPhotosStage();
    });

    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "ghost";
    deleteButton.textContent = "Удалить";
    deleteButton.disabled = !item;
    deleteButton.addEventListener("click", () => {
      state.photoSlots[index] = null;
      invalidateFromPhotos("Слот очищен. Сгенерируйте новый кадр или пересоберите серию.");
    });

    actions.append(selectButton, deleteButton);
    slotCard.append(actions);
    generatedSlots.append(slotCard);
  }
}

function renderPhotosStage() {
  stagePhotos.classList.toggle("hidden", !state.textConfirmed);
  photosGenerateBatchButton.disabled = !state.textConfirmed;
  photosGenerateSelectedButton.disabled = !state.textConfirmed || !(state.sourceBundle?.source?.photos || []).length;
  if (!state.textConfirmed) {
    setBadge("photos", "idle", "ожидание");
    return;
  }

  const photos = state.sourceBundle?.source?.photos || [];
  selectedSourcePhotoLabel.textContent = String(state.selectedSourcePhotoIndex);
  selectedSlotLabel.textContent = String(state.selectedTargetSlot);
  targetSlotSelect.value = String(state.selectedTargetSlot);

  renderSourcePhotos(allSourcePhotoGrid, photos, state.selectedSourcePhotoIndex, (index) => {
    state.selectedSourcePhotoIndex = index;
    renderPhotosStage();
  });
  renderPhotoSlots();

  const filledSlots = state.photoSlots.filter(Boolean).length;
  const generatedSlots = countGeneratedPhotoSlots();
  const blockers = getPhotoPublishBlockers();
  const message = state.photosConfirmed
    ? "Фото подтверждены. Следующий шаг: цена и публикация."
    : blockers.length
    ? blockers[0]
    : filledSlots === 0
    ? "Сначала соберите 4 фото автоматически или заполните слоты вручную."
    : generatedSlots < 4
    ? `Готово AI-фото: ${generatedSlots}/4. Fallback/source-фото нельзя отправлять в WB.`
    : "Все 4 фото сгенерированы. Проверьте слоты и подтвердите шаг.";
  setStatusBox(photosStatus, message, state.photosConfirmed ? "success" : "muted");
  setBadge(
    "photos",
    state.photosConfirmed ? "done" : "active",
    state.photosConfirmed ? "подтверждено" : `${generatedSlots}/4`,
  );
  photosConfirmButton.disabled = blockers.length > 0;
}

function renderPublishStage() {
  stagePublish.classList.toggle("hidden", !state.photosConfirmed);
  draftRefreshButton.disabled = !state.photosConfirmed;
  publishButton.disabled = !state.photosConfirmed;
  if (!state.photosConfirmed) {
    setBadge("publish", "idle", "ожидание");
    return;
  }

  if (!priceInput.value && Number.isFinite(state.sourceBundle?.source?.price)) {
    priceInput.value = String(state.sourceBundle.source.price);
  }

  if (state.draftBundle?.uploadReadiness) {
    const readiness = state.draftBundle.uploadReadiness;
    const lines = [];
    if (readiness.ready) {
      lines.push("Draft готов к отправке.");
    } else {
      lines.push("Draft пока не готов к отправке.");
    }
    if (readiness.blockers?.length) {
      lines.push(`Blockers: ${readiness.blockers.join(" | ")}`);
    }
    if (readiness.warnings?.length) {
      lines.push(`Warnings: ${readiness.warnings.join(" | ")}`);
    }
    setStatusBox(draftStatus, lines.join(" "), readiness.ready ? "success" : "error");
  } else {
    setStatusBox(draftStatus, "Нажмите «Проверить готовность», чтобы увидеть текущие blockers и warnings.", "muted");
  }

  if (state.publishedResult) {
    const publish = state.publishedResult.publish || {};
    publishResultEmpty.classList.add("hidden");
    publishResult.classList.remove("hidden");
    publishStatusValue.textContent = publish.status || "-";
    publishCardIdValue.textContent = publish.card?.nmId ? String(publish.card.nmId) : "-";
    publishVendorCodeValue.textContent = publish.vendorCode || "-";
    publishMediaCountValue.textContent = String(publish.media?.uploadedCount || publish.selectedMediaCount || 0);
    publishMessageValue.textContent = publish.message || "-";
    renderList(publishWarningsList, publish.warnings || []);
    renderList(publishErrorsList, publish.publishErrors || []);
    setBadge("publish", "done", "отправлено");
  } else {
    publishResultEmpty.classList.remove("hidden");
    publishResult.classList.add("hidden");
    setBadge("publish", "active", "готово к проверке");
  }
}

function renderAll() {
  applyModeVisibility();
  renderSourceStage();
  renderCharacteristicsStage();
  renderTextStage();
  renderPhotosStage();
  renderPublishStage();
  renderProgress();
}

async function lookupSource() {
  const rawValue = urlInput.value.trim();
  if (!rawValue) {
    setGlobalStatus("Вставьте ссылку или nmId.", "error");
    return;
  }

  lookupButton.disabled = true;
  setGlobalStatus("Ищу карточку WB и читаю ее публичные данные...", "muted");

  try {
    const bundle = await postJson("/api/wb/source/resolve", { url: rawValue });
    resetDownstreamFromSource();
    state.sourceBundle = bundle;
    state.sourceConfirmed = false;
    state.selectedSourcePreviewIndex = 1;
    state.characteristics = (bundle.source?.characteristics || []).map((item) => ({
      group: item.group || "",
      name: item.name || "",
      value: item.value || "",
    }));
    setGlobalStatus("Карточка найдена. Проверьте, что это нужный товар, и подтвердите первый шаг.", "success");
    renderAll();
  } catch (error) {
    resetWorkflow(true);
    setGlobalStatus(error.message || "Не удалось получить карточку.", "error");
  } finally {
    lookupButton.disabled = false;
  }
}

function confirmSource() {
  if (!state.sourceBundle) {
    setGlobalStatus("Сначала получите карточку.", "error");
    return;
  }
  state.sourceConfirmed = true;
  setGlobalStatus("Карточка подтверждена. Теперь проверьте характеристики.", "success");
  renderAll();
}

function rejectSource() {
  resetWorkflow(true);
  setGlobalStatus("Карточка отклонена. Вставьте другую ссылку и попробуйте снова.", "muted");
}

function confirmCharacteristics() {
  if (!state.sourceConfirmed) {
    setGlobalStatus("Сначала подтвердите карточку источника.", "error");
    return;
  }
  if (!state.characteristics.length) {
    setGlobalStatus("Не найдено характеристик для редактирования.", "error");
    return;
  }

  state.characteristicsConfirmed = true;
  clearPublishResult();
  setGlobalStatus("Характеристики сохранены. Следующий шаг: сгенерировать описание.", "success");
  renderAll();
}

async function refreshDraft(showSuccess = true) {
  if (!state.sourceBundle) {
    setGlobalStatus("Сначала получите карточку.", "error");
    return false;
  }

  try {
    const data = await postJson("/api/wb/draft/build", {
      url: urlInput.value.trim(),
      overrides: collectOverrides(),
      characteristicsText: serializeCharacteristics(),
    });
    state.draftBundle = data;
    renderPublishStage();
    if (showSuccess) {
      setGlobalStatus(
        data.uploadReadiness?.ready
          ? "Draft проверен: карточка готова к публикации."
          : "Draft проверен: перед публикацией остались blockers.",
        data.uploadReadiness?.ready ? "success" : "error",
      );
    }
    return Boolean(data.uploadReadiness?.ready);
  } catch (error) {
    setGlobalStatus(error.message || "Не удалось проверить draft.", "error");
    setStatusBox(draftStatus, error.message || "Не удалось проверить draft.", "error");
    return false;
  }
}

async function generateText() {
  if (!state.characteristicsConfirmed) {
    setGlobalStatus("Сначала подтвердите характеристики.", "error");
    return;
  }

  textGenerateButton.disabled = true;
  setStatusBox(textStatus, "Генерирую описание на основе исходного текста и текущих характеристик...", "muted");

  try {
    const data = await postJson("/api/ai/text/generate", {
      url: urlInput.value.trim(),
      characteristicsText: serializeCharacteristics(),
      sourceTitle: state.sourceBundle?.source?.title || "",
      fallbackToLocal: true,
    });
    state.textResult = {
      ...data,
      title: data.title || "",
      description: data.description || "",
    };
    state.textConfirmed = false;
    state.photoSlots = [null, null, null, null];
    state.photosConfirmed = false;
    clearPublishResult();
    renderAll();
    setStatusBox(
      textStatus,
      data.cacheHit
        ? "Описание взято из кэша. Проверьте текст и подтвердите шаг."
        : "Описание обновлено. Проверьте текст и подтвердите шаг.",
      "success",
    );
    setGlobalStatus("Описание готово к ручной проверке.", "success");
  } catch (error) {
    setStatusBox(textStatus, error.message || "Не удалось сгенерировать описание.", "error");
    setGlobalStatus(error.message || "Не удалось сгенерировать описание.", "error");
  } finally {
    textGenerateButton.disabled = false;
  }
}

function confirmText() {
  if (!state.textResult) {
    setGlobalStatus("Сначала сгенерируйте описание.", "error");
    return;
  }

  state.textResult.title = generatedTitleInput.value.trim();
  state.textResult.description = generatedDescriptionInput.value.trim();
  if (!state.textResult.title || !state.textResult.description) {
    setGlobalStatus("Название и описание не должны быть пустыми.", "error");
    return;
  }

  state.textConfirmed = true;
  setStatusBox(textStatus, "Описание подтверждено. Теперь можно собирать фото.", "success");
  setGlobalStatus("Описание подтверждено. Следующий шаг: фото.", "success");
  renderAll();
}

async function generateBatchPhotos() {
  if (!state.textConfirmed) {
    setGlobalStatus("Сначала подтвердите описание.", "error");
    return;
  }

  photosGenerateBatchButton.disabled = true;
  setStatusBox(photosStatus, "Собираю 4 фото по первым кадрам source-card...", "muted");

  try {
    const data = await postJson("/api/ai/image/generate", {
      url: urlInput.value.trim(),
      designBrief: photoPromptInput.value.trim(),
      forceRefresh: false,
      mode: "batch",
    });
    const items = Array.isArray(data.items) ? data.items.slice(0, 4).map(normalizePhotoItem) : [];
    state.photoSlots = [items[0] || null, items[1] || null, items[2] || null, items[3] || null];
    state.photosConfirmed = false;
    clearPublishResult();
    renderAll();
    setStatusBox(
      photosStatus,
      data.cacheHit
        ? "Серия фото взята из кэша. Проверьте слоты и подтвердите шаг."
        : "Серия фото собрана. Проверьте слоты и подтвердите шаг.",
      "success",
    );
    setGlobalStatus("Фото готовы к ручной проверке.", "success");
  } catch (error) {
    setStatusBox(photosStatus, error.message || "Не удалось собрать фото.", "error");
    setGlobalStatus(error.message || "Не удалось собрать фото.", "error");
  } finally {
    photosGenerateBatchButton.disabled = false;
  }
}

async function generateSelectedPhoto() {
  if (!state.textConfirmed) {
    setGlobalStatus("Сначала подтвердите описание.", "error");
    return;
  }

  photosGenerateSelectedButton.disabled = true;
  setStatusBox(
    photosStatus,
    `Генерирую source-фото ${state.selectedSourcePhotoIndex} в слот ${state.selectedTargetSlot}...`,
    "muted",
  );

  try {
    const data = await postJson("/api/ai/image/generate", {
      url: urlInput.value.trim(),
      photoIndex: state.selectedSourcePhotoIndex,
      designBrief: photoPromptInput.value.trim(),
      forceRefresh: true,
      mode: "single",
    });
    state.photoSlots[state.selectedTargetSlot - 1] = normalizePhotoItem(data);
    state.photosConfirmed = false;
    clearPublishResult();
    renderAll();
    setStatusBox(
      photosStatus,
      `Слот ${state.selectedTargetSlot} обновлен по source-фото ${state.selectedSourcePhotoIndex}.`,
      "success",
    );
    setGlobalStatus("Точечная генерация выполнена. Проверьте слоты и подтвердите шаг.", "success");
  } catch (error) {
    setStatusBox(photosStatus, error.message || "Не удалось обновить выбранное фото.", "error");
    setGlobalStatus(error.message || "Не удалось обновить выбранное фото.", "error");
  } finally {
    photosGenerateSelectedButton.disabled = false;
  }
}

function confirmPhotos() {
  const blockers = getPhotoPublishBlockers();
  if (blockers.length) {
    setGlobalStatus(blockers.slice(0, 2).join(" "), "error");
    return;
  }

  state.photosConfirmed = true;
  setStatusBox(photosStatus, "Фото подтверждены. Теперь можно проверить draft и отправить карточку в WB.", "success");
  setGlobalStatus("Фото подтверждены. Последний шаг: цена и публикация.", "success");
  renderAll();
}

async function publishToWb() {
  const photoBlockers = getPhotoPublishBlockers();
  if (!state.photosConfirmed || photoBlockers.length) {
    if (photoBlockers.length) {
      state.photosConfirmed = false;
      renderAll();
      setGlobalStatus(photoBlockers.slice(0, 2).join(" "), "error");
      return;
    }
    setGlobalStatus("Сначала подтвердите фото.", "error");
    return;
  }
  if (!priceInput.value.trim()) {
    setGlobalStatus("Введите цену перед публикацией.", "error");
    return;
  }

  publishButton.disabled = true;
  setGlobalStatus("Проверяю готовность draft и отправляю карточку в WB...", "muted");

  try {
    const ready = await refreshDraft(false);
    if (!ready) {
      const blockers = state.draftBundle?.uploadReadiness?.blockers || [];
      const blockerHint = blockers.length
        ? ` ${blockers.slice(0, 2).join(" ")}`
        : "";
      setGlobalStatus(`Draft не готов.${blockerHint}`.trim(), "error");
      return;
    }

    const publishData = await postJson("/api/wb/publish", {
      url: urlInput.value.trim(),
      overrides: collectOverrides(),
      characteristicsText: serializeCharacteristics(),
      designBrief: photoPromptInput.value.trim(),
      generatedText: {
        title: generatedTitleInput.value.trim(),
        description: generatedDescriptionInput.value.trim(),
        model: state.textResult?.model || "-",
        status: state.textResult?.status || "generated",
        notes: state.textResult?.notes || [],
      },
      generatedImage: buildGeneratedImageBatch(),
    });

    state.publishedResult = publishData;
    renderAll();
    const publishStatus = publishData.publish?.status || "";
    const publishKind =
      publishStatus === "published" || publishStatus === "updated"
        ? "success"
        : publishStatus === "queued"
        ? "muted"
        : "error";
    setGlobalStatus(publishData.publish?.message || "Запрос на публикацию обработан.", publishKind);
  } catch (error) {
    setGlobalStatus(error.message || "Не удалось отправить карточку в WB.", "error");
  } finally {
    publishButton.disabled = false;
  }
}

lookupForm.addEventListener("submit", (event) => {
  event.preventDefault();
  lookupSource();
});

manualModeButton.addEventListener("click", () => setAppMode("manual"));
autoModeButton.addEventListener("click", () => setAppMode("auto"));
if (designModeButton) {
  designModeButton.addEventListener("click", () => setAppMode("design"));
}
if (kaspiModeButton) {
  kaspiModeButton.addEventListener("click", () => setAppMode("kaspi"));
}
sourceConfirmButton.addEventListener("click", confirmSource);
sourceRejectButton.addEventListener("click", rejectSource);
characteristicsConfirmButton.addEventListener("click", confirmCharacteristics);
textGenerateButton.addEventListener("click", generateText);
textConfirmButton.addEventListener("click", confirmText);
photosGenerateBatchButton.addEventListener("click", generateBatchPhotos);
photosGenerateSelectedButton.addEventListener("click", generateSelectedPhoto);
photosConfirmButton.addEventListener("click", confirmPhotos);
draftRefreshButton.addEventListener("click", () => refreshDraft(true));
publishButton.addEventListener("click", publishToWb);

targetSlotSelect.addEventListener("change", () => {
  state.selectedTargetSlot = Number(targetSlotSelect.value || 1);
  renderPhotosStage();
});

if (!urlInput.value.trim()) {
  urlInput.value = "";
}

setGlobalStatus(
  "Вставьте ссылку. После этого система пройдет стадии по очереди и на каждой будет ждать подтверждение.",
  "muted",
);
window.setWbAppMode = setAppMode;
window.getWbAppMode = () => state.uiMode;
renderAll();
