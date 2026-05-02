const CONFIG_KEY = "config";
const FEED_KEY = "feed.xml";
const STATUS_KEY = "status";
const DEFAULT_CITY_ID = "750000000";
const DEFAULT_OWN_MERCHANT_NAME = "MiraCYL";
const OFFERS_URL_TEMPLATE = "https://kaspi.kz/yml/offer-view/offers/";

export default {
  async fetch(request, env, ctx) {
    try {
      if (request.method === "OPTIONS") {
        return withCors(new Response(null, { status: 204 }));
      }

      const url = new URL(request.url);
      if (url.pathname === "/" || url.pathname === "/health") {
        return jsonResponse({ ok: true, service: "dos-seller-kaspi-demping" });
      }
      if (url.pathname === "/status" && request.method === "GET") {
        return jsonResponse(await readStatus(env));
      }
      if (url.pathname === "/feed.xml" && request.method === "GET") {
        return xmlResponse(await readFeed(env));
      }
      if (url.pathname === "/sync" && request.method === "POST") {
        requireAdmin(request, env);
        const payload = await request.json();
        const config = normalizeConfig(payload);
        await env.STATE.put(CONFIG_KEY, JSON.stringify(config));
        const feed = buildFeedXml(config);
        await env.STATE.put(FEED_KEY, feed);
        const status = buildStatus({
          status: "synced",
          trigger: "sync",
          config,
          checkedCount: 0,
          changedCount: 0,
          errors: [],
        });
        await env.STATE.put(STATUS_KEY, JSON.stringify(status));
        return jsonResponse(status);
      }
      if (url.pathname === "/run" && request.method === "POST") {
        requireAdmin(request, env);
        const status = await runCycle(env, "manual");
        return jsonResponse(status);
      }
      if (url.pathname === "/mirror" && request.method === "POST") {
        requireAdmin(request, env);
        const payload = await request.json();
        const feed = String(payload.feed || "");
        if (!feed.includes("<kaspi_catalog") && !feed.includes(":kaspi_catalog")) {
          return jsonResponse({ ok: false, error: "invalid_feed" }, 400);
        }
        const status = payload.status && typeof payload.status === "object" ? payload.status : {};
        const mirroredStatus = {
          ...status,
          ok: status.ok !== false,
          status: String(status.status || "mirrored"),
          mirroredAt: nowIso(),
          feedUrl: status.feedUrl || "/feed.xml",
        };
        await env.STATE.put(FEED_KEY, feed);
        await env.STATE.put(STATUS_KEY, JSON.stringify(mirroredStatus));
        return jsonResponse(mirroredStatus);
      }
      if (url.pathname === "/kaspi-api" && request.method === "POST") {
        requireAdmin(request, env);
        return await proxyKaspiApi(request);
      }
      return jsonResponse({ ok: false, error: "not_found" }, 404);
    } catch (error) {
      return jsonResponse(
        {
          ok: false,
          error: "worker_error",
          message: error && error.message ? String(error.message) : String(error),
        },
        error && error.status ? error.status : 500,
      );
    }
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(runCycle(env, "cron"));
  },
};

async function runCycle(env, trigger) {
  const config = await readConfig(env);
  const products = config.products;
  const groupQuery = String(config.groupQuery || "").trim().toLowerCase();
  const errors = [];
  let checkedCount = 0;
  let changedCount = 0;

  for (const product of products) {
    if (!isMonitoredProduct(product, groupQuery)) {
      continue;
    }
    checkedCount += 1;
    try {
      const snapshot = await fetchMarketSnapshot(product, config);
      const beforePrice = effectiveFeedPrice(product);
      const suggestedPrice = calculateSuggestedPrice(product, snapshot);
      applySnapshot(product, snapshot);
      if (suggestedPrice && suggestedPrice !== beforePrice) {
        product.suggestedPrice = suggestedPrice;
        changedCount += 1;
      }
      product.monitorError = "";
      product.lastCheckAt = nowIso();
    } catch (error) {
      product.monitorError = error && error.message ? String(error.message) : String(error);
      product.lastCheckAt = nowIso();
      errors.push({ sku: product.sku, message: product.monitorError });
    }
  }

  config.lastRunAt = nowIso();
  const feed = buildFeedXml(config);
  await env.STATE.put(CONFIG_KEY, JSON.stringify(config));
  await env.STATE.put(FEED_KEY, feed);

  const status = buildStatus({
    status: errors.length ? "partial" : "completed",
    trigger,
    config,
    checkedCount,
    changedCount,
    errors,
  });
  await env.STATE.put(STATUS_KEY, JSON.stringify(status));
  await maybeSendTelegram(env, config, status);
  return status;
}

async function readConfig(env) {
  const raw = await env.STATE.get(CONFIG_KEY);
  if (!raw) {
    const error = new Error("Cloud демпинг еще не синхронизирован с локальным dos_seller.");
    error.status = 409;
    throw error;
  }
  return normalizeConfig(JSON.parse(raw));
}

async function readStatus(env) {
  const raw = await env.STATE.get(STATUS_KEY);
  return raw ? JSON.parse(raw) : { ok: true, status: "empty" };
}

async function readFeed(env) {
  const raw = await env.STATE.get(FEED_KEY);
  if (raw) {
    return raw;
  }
  const config = await readConfig(env);
  return buildFeedXml(config);
}

function normalizeConfig(payload) {
  const products = Array.isArray(payload.products) ? payload.products : [];
  return {
    company: String(payload.company || payload.merchantId || "").trim(),
    merchantId: String(payload.merchantId || payload.company || "").trim(),
    groupQuery: String(payload.groupQuery || "").trim(),
    cityId: String(payload.cityId || DEFAULT_CITY_ID).trim(),
    ownMerchantName: String(payload.ownMerchantName || DEFAULT_OWN_MERCHANT_NAME).trim(),
    syncedAt: String(payload.syncedAt || nowIso()),
    lastRunAt: String(payload.lastRunAt || ""),
    products: products.map(normalizeProduct),
  };
}

function normalizeProduct(item) {
  const product = item && typeof item === "object" ? item : {};
  return {
    sku: String(product.sku || "").trim(),
    model: String(product.model || "").trim(),
    brand: String(product.brand || "").trim(),
    currentPrice: normalizePrice(product.currentPrice),
    suggestedPrice: normalizePrice(product.suggestedPrice),
    minPrice: normalizePrice(product.minPrice),
    maxPrice: normalizePrice(product.maxPrice),
    step: normalizePrice(product.step) || 1,
    group: String(product.group || "").trim(),
    enabled: product.enabled === true,
    publicCardUrl: String(product.publicCardUrl || "").trim(),
    productCode: String(product.productCode || extractProductCode(product.publicCardUrl) || extractProductCodeFromSku(product.sku) || "").trim(),
    availabilities: Array.isArray(product.availabilities) ? product.availabilities.map(normalizeAvailability) : [],
    marketPrice: normalizePrice(product.marketPrice),
    marketSeller: String(product.marketSeller || ""),
    competitorPrice: normalizePrice(product.competitorPrice),
    competitorSeller: String(product.competitorSeller || ""),
    ownOfferPrice: normalizePrice(product.ownOfferPrice),
    ownOfferPosition: normalizePrice(product.ownOfferPosition),
    monitorError: String(product.monitorError || ""),
    lastCheckAt: String(product.lastCheckAt || ""),
  };
}

function normalizeAvailability(item) {
  const availability = item && typeof item === "object" ? item : {};
  return {
    available: String(availability.available || "yes"),
    storeId: String(availability.storeId || ""),
    stockCount: String(availability.stockCount || "0"),
    preOrder: String(availability.preOrder || ""),
  };
}

function isMonitoredProduct(product, groupQuery) {
  if (!product || !product.sku || product.enabled !== true) {
    return false;
  }
  if (groupQuery && String(product.group || "").trim().toLowerCase() !== groupQuery) {
    return false;
  }
  return Boolean(product.productCode || product.publicCardUrl);
}

async function fetchMarketSnapshot(product, config) {
  const productId = product.productCode || extractProductCode(product.publicCardUrl);
  if (!productId) {
    throw new Error("Не найден код товара Kaspi.");
  }
  const referer = product.publicCardUrl || `https://kaspi.kz/shop/p/product-${productId}/`;
  const response = await fetch(`${OFFERS_URL_TEMPLATE}${encodeURIComponent(productId)}`, {
    method: "POST",
    headers: {
      "Accept": "application/json, text/plain, */*",
      "Accept-Language": "ru-RU,ru;q=0.9",
      "Content-Type": "application/json",
      "Referer": referer,
      "X-KS-City": config.cityId || DEFAULT_CITY_ID,
    },
    body: JSON.stringify({
      cityId: config.cityId || DEFAULT_CITY_ID,
      sort: true,
      limit: 10,
      page: 0,
    }),
  });
  if (!response.ok) {
    return fetchSchemaMarketSnapshot(product, `Kaspi offers HTTP ${response.status}`);
  }
  const payload = await response.json();
  const offers = payload && Array.isArray(payload.offers) ? payload.offers : [];
  if (!offers.length) {
    throw new Error("Kaspi не вернул список продавцов.");
  }
  return extractSnapshotFromOffers(offers, config.ownMerchantName || DEFAULT_OWN_MERCHANT_NAME);
}

async function fetchSchemaMarketSnapshot(product, fallbackReason) {
  if (!product.publicCardUrl) {
    throw new Error(fallbackReason);
  }
  const response = await fetch(product.publicCardUrl, {
    method: "GET",
    headers: {
      "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
      "Accept-Language": "ru-RU,ru;q=0.9",
    },
  });
  if (!response.ok) {
    throw new Error(`${fallbackReason}; public card HTTP ${response.status}`);
  }
  const page = await response.text();
  const price = extractSchemaPrice(page);
  if (!price) {
    throw new Error(`${fallbackReason}; на публичной карточке не найдена цена`);
  }
  const currentPrice = effectiveFeedPrice(product);
  const competitorPrice = currentPrice && price < currentPrice ? price : null;
  return {
    marketPrice: price,
    marketSeller: "",
    marketMerchantId: "",
    marketMerchantSku: "",
    competitorPrice,
    competitorSeller: "",
    competitorMerchantId: "",
    competitorMerchantSku: "",
    ownOfferPrice: currentPrice || null,
    ownOfferIsLowest: competitorPrice === null,
    ownOfferPosition: competitorPrice === null ? 1 : null,
    offerCount: null,
    source: "schema_fallback",
    fallbackReason,
  };
}

function extractSnapshotFromOffers(offers, ownMerchantName) {
  const ownName = normalizeMerchantName(ownMerchantName);
  const parsed = [];
  for (const offer of offers) {
    if (!offer || typeof offer !== "object") {
      continue;
    }
    const price = normalizePrice(offer.price);
    if (!price) {
      continue;
    }
    parsed.push({
      price,
      merchantName: String(offer.merchantName || "").trim(),
      merchantId: String(offer.merchantId || "").trim(),
      merchantSku: String(offer.merchantSku || "").trim(),
    });
  }
  if (!parsed.length) {
    throw new Error("Kaspi не вернул цены продавцов.");
  }
  parsed.sort((left, right) => left.price - right.price);
  const lowest = parsed[0];
  let ownOffer = null;
  let ownOfferPosition = null;
  let competitor = null;
  for (let index = 0; index < parsed.length; index += 1) {
    const offer = parsed[index];
    if (normalizeMerchantName(offer.merchantName) === ownName) {
      if (!ownOffer) {
        ownOffer = offer;
        ownOfferPosition = index + 1;
      }
      continue;
    }
    if (!competitor) {
      competitor = offer;
    }
  }
  return {
    marketPrice: lowest.price,
    marketSeller: lowest.merchantName,
    marketMerchantId: lowest.merchantId,
    marketMerchantSku: lowest.merchantSku,
    competitorPrice: competitor ? competitor.price : null,
    competitorSeller: competitor ? competitor.merchantName : "",
    competitorMerchantId: competitor ? competitor.merchantId : "",
    competitorMerchantSku: competitor ? competitor.merchantSku : "",
    ownOfferPrice: ownOffer ? ownOffer.price : null,
    ownOfferIsLowest: ownOfferPosition === 1,
    ownOfferPosition,
    offerCount: parsed.length,
  };
}

function calculateSuggestedPrice(product, snapshot) {
  const competitorPrice = normalizePrice(snapshot.competitorPrice);
  const currentPrice = normalizePrice(snapshot.ownOfferPrice) || effectiveFeedPrice(product);
  if (!competitorPrice) {
    return currentPrice;
  }
  const step = normalizePrice(product.step) || 1;
  let target = competitorPrice - step;
  const minPrice = normalizePrice(product.minPrice);
  const maxPrice = normalizePrice(product.maxPrice);
  if (minPrice && target < minPrice) {
    target = minPrice;
  }
  if (maxPrice && target > maxPrice) {
    target = maxPrice;
  }
  return target > 0 ? target : currentPrice;
}

function applySnapshot(product, snapshot) {
  product.marketPrice = snapshot.marketPrice;
  product.marketSeller = snapshot.marketSeller;
  product.marketMerchantId = snapshot.marketMerchantId;
  product.marketMerchantSku = snapshot.marketMerchantSku;
  product.competitorPrice = snapshot.competitorPrice;
  product.competitorSeller = snapshot.competitorSeller;
  product.competitorMerchantId = snapshot.competitorMerchantId;
  product.competitorMerchantSku = snapshot.competitorMerchantSku;
  product.ownOfferPrice = snapshot.ownOfferPrice;
  product.ownOfferIsLowest = snapshot.ownOfferIsLowest;
  product.ownOfferPosition = snapshot.ownOfferPosition;
  product.offerCount = snapshot.offerCount;
  product.marketSource = snapshot.source || "offers";
  product.marketFallbackReason = snapshot.fallbackReason || "";
}

function buildFeedXml(config) {
  const lines = [
    '<?xml version="1.0" encoding="utf-8"?>',
    `<kaspi_catalog date="${escapeXml(nowIso())}" xmlns="kaspiShopping" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="kaspiShopping http://kaspi.kz/kaspishopping.xsd">`,
    `  <company>${escapeXml(config.company || config.merchantId)}</company>`,
    `  <merchantid>${escapeXml(config.merchantId || config.company)}</merchantid>`,
    "  <offers>",
  ];
  for (const product of config.products) {
    if (!product.sku) {
      continue;
    }
    const price = effectiveFeedPrice(product);
    if (!price) {
      continue;
    }
    lines.push(`    <offer sku="${escapeXml(product.sku)}">`);
    lines.push(`      <model>${escapeXml(product.model)}</model>`);
    lines.push(`      <brand>${escapeXml(product.brand)}</brand>`);
    lines.push("      <availabilities>");
    const availabilities = product.availabilities.length
      ? product.availabilities
      : [{ available: "yes", storeId: "", stockCount: "0", preOrder: "" }];
    for (const availability of availabilities) {
      const attrs = [
        `available="${escapeXml(availability.available || "yes")}"`,
        `storeId="${escapeXml(availability.storeId || "")}"`,
        `stockCount="${escapeXml(availability.stockCount || "0")}"`,
      ];
      if (availability.preOrder) {
        attrs.push(`preOrder="${escapeXml(availability.preOrder)}"`);
      }
      lines.push(`        <availability ${attrs.join(" ")}/>`);
    }
    lines.push("      </availabilities>");
    lines.push(`      <price>${price}</price>`);
    lines.push("    </offer>");
  }
  lines.push("  </offers>");
  lines.push("</kaspi_catalog>");
  return `${lines.join("\n")}\n`;
}

function effectiveFeedPrice(product) {
  return normalizePrice(product.suggestedPrice) || normalizePrice(product.currentPrice);
}

function buildStatus({ status, trigger, config, checkedCount, changedCount, errors }) {
  const activeCount = config.products.filter((product) =>
    isMonitoredProduct(product, String(config.groupQuery || "").trim().toLowerCase()),
  ).length;
  return {
    ok: status !== "failed",
    status,
    trigger,
    groupQuery: config.groupQuery,
    checkedAt: nowIso(),
    lastRunAt: config.lastRunAt || nowIso(),
    checkedCount,
    changedCount,
    errorCount: errors.length,
    errors: errors.slice(0, 20),
    productCount: config.products.length,
    activeCount,
    feedUrl: "/feed.xml",
  };
}

async function maybeSendTelegram(env, config, status) {
  if (!env.TELEGRAM_BOT_TOKEN || !env.TELEGRAM_CHAT_IDS) {
    return;
  }
  const chatIds = String(env.TELEGRAM_CHAT_IDS)
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  if (!chatIds.length) {
    return;
  }
  const message = [
    "Демпинг Cloud",
    `Группа: ${status.groupQuery || "-"}`,
    `Проверено: ${status.checkedCount}`,
    `Изменено: ${status.changedCount}`,
    `Ошибок: ${status.errorCount}`,
  ].join("\n");
  await Promise.all(
    chatIds.map((chatId) =>
      fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chat_id: chatId, text: message }),
      }).catch(() => null),
    ),
  );
}

async function proxyKaspiApi(request) {
  const payload = await request.json();
  const target = new URL(String(payload.url || ""));
  const method = String(payload.method || "GET").trim().toUpperCase();
  if (
    target.protocol !== "https:" ||
    target.hostname !== "kaspi.kz" ||
    !target.pathname.startsWith("/shop/api/v2/")
  ) {
    return jsonResponse({ ok: false, error: "invalid_kaspi_target" }, 400);
  }
  if (!["GET", "POST"].includes(method)) {
    return jsonResponse({ ok: false, error: "invalid_kaspi_method" }, 400);
  }

  const headers = new Headers();
  const sourceHeaders = payload.headers && typeof payload.headers === "object" ? payload.headers : {};
  const normalizedHeaders = {};
  for (const [key, value] of Object.entries(sourceHeaders)) {
    normalizedHeaders[String(key).toLowerCase()] = value;
  }
  for (const name of ["Accept", "Content-Type", "X-Auth-Token", "User-Agent"]) {
    const value = normalizedHeaders[name.toLowerCase()];
    if (value) {
      headers.set(name, String(value));
    }
  }
  if (!headers.has("User-Agent")) {
    headers.set("User-Agent", "Mozilla/5.0 dos-seller-kaspi-proxy");
  }

  const response = await fetch(target.toString(), {
    method,
    headers,
    body: method === "GET" ? undefined : String(payload.body || ""),
  });
  const content = await response.text();
  return jsonResponse({
    ok: true,
    status: response.status,
    content,
    contentType: response.headers.get("content-type") || "",
  });
}

function requireAdmin(request, env) {
  const expected = String(env.ADMIN_TOKEN || "");
  const headerToken = request.headers.get("x-dos-seller-token") || "";
  const auth = request.headers.get("authorization") || "";
  const bearer = auth.toLowerCase().startsWith("bearer ") ? auth.slice(7).trim() : "";
  if (!expected || (headerToken !== expected && bearer !== expected)) {
    const error = new Error("Unauthorized");
    error.status = 401;
    throw error;
  }
}

function jsonResponse(payload, status = 200) {
  return withCors(
    new Response(JSON.stringify(payload, null, 2), {
      status,
      headers: { "Content-Type": "application/json; charset=utf-8" },
    }),
  );
}

function xmlResponse(payload) {
  return new Response(payload, {
    status: 200,
    headers: {
      "Content-Type": "application/xml; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
}

function withCors(response) {
  const headers = new Headers(response.headers);
  headers.set("Access-Control-Allow-Origin", "*");
  headers.set("Access-Control-Allow-Methods", "GET,POST,OPTIONS");
  headers.set("Access-Control-Allow-Headers", "Content-Type,Authorization,X-Dos-Seller-Token");
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

function normalizePrice(value) {
  if (typeof value === "number" && Number.isFinite(value)) {
    return Math.round(value);
  }
  const digits = String(value ?? "").replace(/[^\d]/g, "");
  if (!digits) {
    return null;
  }
  const parsed = Number.parseInt(digits, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

function normalizeMerchantName(value) {
  return String(value || "").trim().toLowerCase().replace(/\s+/g, " ");
}

function extractProductCode(value) {
  const match = String(value || "").match(/-(\d{6,})\/?$/);
  return match ? match[1] : "";
}

function extractProductCodeFromSku(value) {
  const match = String(value || "").match(/^(\d{6,})_/);
  return match ? match[1] : "";
}

function extractSchemaPrice(page) {
  const productJsonMatch = String(page || "").match(
    /<script[^>]+type=["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi,
  );
  if (!productJsonMatch) {
    return null;
  }
  for (const script of productJsonMatch) {
    if (!script.includes('"@type": "Product"') && !script.includes('"@type":"Product"')) {
      continue;
    }
    const priceMatch = script.match(/"price"\s*:\s*"?(\d[\d\s]*)"?/);
    if (priceMatch) {
      return normalizePrice(priceMatch[1]);
    }
  }
  return null;
}

function escapeXml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

function nowIso() {
  return new Date().toISOString();
}
