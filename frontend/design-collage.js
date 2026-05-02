const designCollageProductInput = document.querySelector("#design-collage-product-input");
const designCollageFileInput = document.querySelector("#design-collage-file-input");
const designCollageBriefInput = document.querySelector("#design-collage-brief-input");
const designCollageStatus = document.querySelector("#design-collage-status");
const designCollageGenerateButton = document.querySelector("#design-collage-generate-button");
const designCollageClearButton = document.querySelector("#design-collage-clear-button");
const designCollageSourceList = document.querySelector("#design-collage-source-list");
const designCollageResult = document.querySelector("#design-collage-result");

const DESIGN_COLLAGE_MAX_FILES = 12;
const DESIGN_COLLAGE_MAX_TOTAL_BYTES = 32 * 1024 * 1024;
const DESIGN_COLLAGE_ALLOWED_TYPES = new Set([
  "image/jpeg",
  "image/png",
  "image/webp",
  "application/pdf",
]);

const designCollageState = {
  files: [],
  result: null,
};

function designCollageSetStatus(message, kind = "muted") {
  if (!designCollageStatus) {
    return;
  }
  designCollageStatus.textContent = message;
  designCollageStatus.className = `status-box ${kind}`;
}

function designCollageFormatBytes(value) {
  const bytes = Number(value || 0);
  if (bytes >= 1024 * 1024) {
    return `${(bytes / 1024 / 1024).toFixed(1)} МБ`;
  }
  if (bytes >= 1024) {
    return `${Math.round(bytes / 1024)} КБ`;
  }
  return `${bytes} Б`;
}

function designCollageInferMimeType(file) {
  if (file.type) {
    return file.type;
  }
  const name = file.name.toLowerCase();
  if (name.endsWith(".jpg") || name.endsWith(".jpeg")) {
    return "image/jpeg";
  }
  if (name.endsWith(".png")) {
    return "image/png";
  }
  if (name.endsWith(".webp")) {
    return "image/webp";
  }
  if (name.endsWith(".pdf")) {
    return "application/pdf";
  }
  return "";
}

function designCollageValidateFiles(files) {
  if (!files.length) {
    throw new Error("Добавьте хотя бы одно фото или PDF.");
  }
  if (files.length > DESIGN_COLLAGE_MAX_FILES) {
    throw new Error(`Можно загрузить не больше ${DESIGN_COLLAGE_MAX_FILES} файлов.`);
  }
  const totalBytes = files.reduce((sum, file) => sum + file.size, 0);
  if (totalBytes > DESIGN_COLLAGE_MAX_TOTAL_BYTES) {
    throw new Error("Общий размер файлов больше 32 МБ.");
  }
  files.forEach((file) => {
    const mimeType = designCollageInferMimeType(file);
    if (!DESIGN_COLLAGE_ALLOWED_TYPES.has(mimeType)) {
      throw new Error(`Файл ${file.name}: поддерживаются JPG, PNG, WEBP и PDF.`);
    }
  });
}

function designCollageRenderSources() {
  if (!designCollageSourceList) {
    return;
  }
  designCollageSourceList.replaceChildren();
  if (!designCollageState.files.length) {
    const empty = document.createElement("div");
    empty.className = "empty-box";
    empty.textContent = "Файлы не выбраны.";
    designCollageSourceList.append(empty);
    return;
  }

  designCollageState.files.forEach((file, index) => {
    const card = document.createElement("article");
    card.className = "design-collage-file-card";

    const mimeType = designCollageInferMimeType(file);
    if (mimeType.startsWith("image/")) {
      const image = document.createElement("img");
      image.src = URL.createObjectURL(file);
      image.alt = file.name || `Фото ${index + 1}`;
      image.onload = () => URL.revokeObjectURL(image.src);
      card.append(image);
    } else {
      const pdfBadge = document.createElement("div");
      pdfBadge.className = "design-collage-pdf-badge";
      pdfBadge.textContent = "PDF";
      card.append(pdfBadge);
    }

    const title = document.createElement("strong");
    title.textContent = file.name || `Файл ${index + 1}`;
    card.append(title);

    const meta = document.createElement("span");
    meta.textContent = `${mimeType || "unknown"} | ${designCollageFormatBytes(file.size)}`;
    card.append(meta);

    designCollageSourceList.append(card);
  });
}

function designCollageFileToPayload(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error(`Не удалось прочитать файл ${file.name}.`));
    reader.onload = () => {
      const value = String(reader.result || "");
      const data = value.includes(",") ? value.split(",", 2)[1] : value;
      resolve({
        name: file.name,
        mimeType: designCollageInferMimeType(file),
        data,
      });
    };
    reader.readAsDataURL(file);
  });
}

function designCollagePostJson(path, payload) {
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  })
    .then(async (response) => {
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.message || "Запрос генерации завершился ошибкой.");
      }
      return data;
    })
    .catch((error) => {
      if (String(error?.message || "") === "Failed to fetch") {
        throw new Error("Не удалось подключиться к локальному серверу DOS Seller.");
      }
      throw error;
    });
}

function designCollageRenderResult() {
  if (!designCollageResult) {
    return;
  }
  designCollageResult.replaceChildren();
  const result = designCollageState.result;
  if (!result) {
    const empty = document.createElement("div");
    empty.className = "empty-box";
    empty.textContent = "Коллаж еще не создан.";
    designCollageResult.append(empty);
    return;
  }

  const image = document.createElement("img");
  image.className = "design-collage-result-image";
  image.alt = "Сгенерированный коллаж";
  image.src = `${result.imageUrl}?t=${Date.now()}`;
  designCollageResult.append(image);

  const meta = document.createElement("div");
  meta.className = "meta-grid compact";
  const sourceCount = Array.isArray(result.sourceFiles) ? result.sourceFiles.length : 0;
  meta.innerHTML = [
    `<p><strong>Модель:</strong> ${result.model || "-"}</p>`,
    `<p><strong>Файлов:</strong> ${sourceCount}</p>`,
    `<p><strong>Размер:</strong> ${designCollageFormatBytes(result.fileSizeBytes)}</p>`,
    `<p><strong>Формат:</strong> ${result.mimeType || "-"}</p>`,
  ].join("");
  designCollageResult.append(meta);

  const actions = document.createElement("div");
  actions.className = "action-row";
  const openLink = document.createElement("a");
  openLink.className = "button-link";
  openLink.href = result.imageUrl;
  openLink.target = "_blank";
  openLink.rel = "noopener";
  openLink.textContent = "Открыть изображение";
  actions.append(openLink);

  const downloadLink = document.createElement("a");
  downloadLink.className = "button-link";
  downloadLink.href = result.downloadUrl || result.imageUrl;
  downloadLink.download = result.filename || "miracyl-collage.png";
  downloadLink.textContent = "Скачать коллаж";
  actions.append(downloadLink);
  designCollageResult.append(actions);
}

async function designCollageGenerate() {
  try {
    designCollageValidateFiles(designCollageState.files);
  } catch (error) {
    designCollageSetStatus(error.message || "Проверьте файлы.", "error");
    return;
  }

  designCollageGenerateButton.disabled = true;
  designCollageSetStatus("Готовлю файлы и отправляю в Gemini...", "muted");
  try {
    const files = await Promise.all(designCollageState.files.map(designCollageFileToPayload));
    const result = await designCollagePostJson("/api/design-collage/generate", {
      productName: designCollageProductInput ? designCollageProductInput.value.trim() : "",
      designBrief: designCollageBriefInput ? designCollageBriefInput.value.trim() : "",
      files,
    });
    designCollageState.result = result;
    designCollageRenderResult();
    designCollageSetStatus("Коллаж готов.", "success");
  } catch (error) {
    designCollageSetStatus(error.message || "Не удалось сгенерировать коллаж.", "error");
  } finally {
    designCollageGenerateButton.disabled = false;
  }
}

function designCollageClear() {
  designCollageState.files = [];
  designCollageState.result = null;
  if (designCollageFileInput) {
    designCollageFileInput.value = "";
  }
  if (designCollageProductInput) {
    designCollageProductInput.value = "";
  }
  if (designCollageBriefInput) {
    designCollageBriefInput.value = "";
  }
  designCollageRenderSources();
  designCollageRenderResult();
  designCollageSetStatus("Добавьте файлы и запустите генерацию.", "muted");
}

if (designCollageFileInput) {
  designCollageFileInput.addEventListener("change", () => {
    const selectedFiles = Array.from(designCollageFileInput.files || []);
    try {
      designCollageValidateFiles(selectedFiles);
      designCollageState.files = selectedFiles;
      designCollageSetStatus(`Выбрано файлов: ${selectedFiles.length}.`, "muted");
    } catch (error) {
      designCollageState.files = [];
      designCollageFileInput.value = "";
      designCollageSetStatus(error.message || "Проверьте файлы.", "error");
    }
    designCollageRenderSources();
  });
}

if (designCollageGenerateButton) {
  designCollageGenerateButton.addEventListener("click", designCollageGenerate);
}

if (designCollageClearButton) {
  designCollageClearButton.addEventListener("click", designCollageClear);
}

designCollageRenderSources();
designCollageRenderResult();
