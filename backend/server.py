from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from backend.ai_clients import AIRequestError, generate_product_copy
from backend.auto_discovery_service import AutoDiscoveryError
from backend.auto_queue_service import (
    get_auto_queue_job,
    start_auto_discovery_queue,
    start_auto_queue,
)
from backend.config import ConfigError, load_config
from backend.design_collage_service import (
    DesignCollageError,
    generate_design_collage,
    get_design_collage_file,
)
from backend.draft_builder import build_draft
from backend.kaspi_waybill_service import (
    KaspiWaybillError,
    download_kaspi_waybill_pdf,
    form_kaspi_waybills,
    list_kaspi_waybill_orders,
    merge_kaspi_waybill_pdfs,
)
from backend.kaspi_pricing_service import (
    KaspiPricingError,
    apply_kaspi_pricing_bulk_rules,
    assign_kaspi_pricing_group,
    build_kaspi_pricing_feed,
    delete_kaspi_pricing_group,
    get_kaspi_pricing_auto_status,
    get_kaspi_pricing_feed_bytes,
    import_kaspi_pricing_catalog,
    list_kaspi_pricing_products,
    refresh_kaspi_pricing_market_snapshot,
    remove_kaspi_pricing_group_items,
    restore_kaspi_pricing_auto_cycle_if_configured,
    run_kaspi_pricing_auto_cycle_now,
    save_kaspi_pricing_products,
    start_kaspi_pricing_auto_cycle,
    stop_kaspi_pricing_auto_cycle,
)
from backend.kaspi_pricing_cabinet_service import (
    KaspiPricingCabinetError,
    get_kaspi_pricing_cabinet_status,
    start_kaspi_pricing_cabinet_authorization,
)
from backend.kaspi_pricing_push_service import (
    KaspiPricingPushError,
    get_kaspi_pricing_push_status,
    preview_kaspi_pricing_push,
    start_kaspi_pricing_push,
)
from backend.kaspi_pricing_telegram_bot import (
    start_kaspi_pricing_telegram_bot_if_configured,
    stop_kaspi_pricing_telegram_bot,
)
from backend.wb_api import WBRequestError, fetch_wb_status
from backend.wb_pipeline import PipelineValidationError, build_pipeline_preview
from backend.wb_requirements import get_publication_requirements
from backend.wb_source import (
    WBSourceError,
    apply_characteristics_override,
    fetch_source_photo_asset_from_source,
    resolve_source_bundle,
)
from backend.workflow_logger import (
    append_workflow_log,
    read_recent_workflow_history,
    read_workflow_history_item,
    read_recent_workflow_logs,
)
from backend.workflow_service import (
    build_local_text_fallback,
    generate_image_with_fallback,
    generate_image_set_with_fallback,
    publish_draft_to_wb,
    generate_text_from_source_bundle,
    run_autorun_workflow,
)


ROOT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"
STATIC_ROUTES = {
    "/": FRONTEND_DIR / "index.html",
    "/index.html": FRONTEND_DIR / "index.html",
    "/styles.css": FRONTEND_DIR / "styles.css",
    "/app.js": FRONTEND_DIR / "app.js",
    "/auto-mode.js": FRONTEND_DIR / "auto-mode.js",
    "/design-collage.js": FRONTEND_DIR / "design-collage.js",
    "/kaspi-mode.js": FRONTEND_DIR / "kaspi-mode.js",
    "/kaspi-pricing.js": FRONTEND_DIR / "kaspi-pricing.js",
}
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def _kaspi_pricing_include_items_kwargs(payload: dict[str, Any]) -> dict[str, bool]:
    if payload.get("includeItems") is False:
        return {"include_items": False}
    return {}


class AppHandler(BaseHTTPRequestHandler):
    server_version = "WBPipelinePrototype/0.1"

    def do_GET(self) -> None:
        parsed_path = urlparse(self.path)
        route_path = parsed_path.path
        if self.path == "/api/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return
        if self.path == "/api/config/status":
            self._send_json(HTTPStatus.OK, self._config_status())
            return
        if self.path == "/api/wb/status":
            self._handle_wb_status()
            return
        if route_path == "/api/kaspi/waybills/file":
            self._handle_kaspi_waybill_file(parsed_path.query)
            return
        if route_path == "/api/kaspi/pricing/feed.xml":
            self._handle_kaspi_pricing_feed()
            return
        if route_path == "/api/kaspi/pricing/auto/status":
            self._handle_kaspi_pricing_auto_status()
            return
        if route_path == "/api/kaspi/pricing/cabinet/status":
            self._handle_kaspi_pricing_cabinet_status()
            return
        if route_path == "/api/kaspi/pricing/push/status":
            self._handle_kaspi_pricing_push_status()
            return
        if route_path.startswith("/api/design-collage/file/"):
            self._handle_design_collage_file(
                route_path.removeprefix("/api/design-collage/file/"),
                parsed_path.query,
            )
            return
        if self.path == "/api/wb/publication-requirements":
            self._send_json(HTTPStatus.OK, get_publication_requirements())
            return
        if self.path == "/api/workflow/logs":
            self._send_json(HTTPStatus.OK, {"items": read_recent_workflow_logs()})
            return
        if self.path == "/api/workflow/history":
            self._send_json(HTTPStatus.OK, {"items": read_recent_workflow_history()})
            return

        file_path = STATIC_ROUTES.get(route_path)
        if file_path and file_path.exists():
            self._send_file(file_path)
            return

        self._send_json(
            HTTPStatus.NOT_FOUND,
            {"error": "not_found", "message": "Route not found."},
        )

    def do_POST(self) -> None:
        if self.path == "/api/pipeline/preview":
            self._handle_pipeline_preview()
            return
        if self.path == "/api/wb/source/resolve":
            self._handle_wb_source_resolve()
            return
        if self.path == "/api/wb/draft/build":
            self._handle_wb_draft_build()
            return
        if self.path == "/api/wb/publish":
            self._handle_wb_publish()
            return
        if self.path == "/api/workflow/autorun":
            self._handle_workflow_autorun()
            return
        if self.path == "/api/ai/text/generate":
            self._handle_text_generation()
            return
        if self.path == "/api/ai/image/generate":
            self._handle_image_generation()
            return
        if self.path == "/api/design-collage/generate":
            self._handle_design_collage_generate()
            return
        if self.path == "/api/workflow/history/item":
            self._handle_workflow_history_item()
            return
        if self.path == "/api/workflow/auto-queue/start":
            self._handle_auto_queue_start()
            return
        if self.path == "/api/workflow/auto-queue/status":
            self._handle_auto_queue_status()
            return
        if self.path == "/api/workflow/auto-discovery/start":
            self._handle_auto_discovery_start()
            return
        if self.path == "/api/kaspi/waybills/orders":
            self._handle_kaspi_waybill_orders()
            return
        if self.path == "/api/kaspi/waybills/form":
            self._handle_kaspi_waybill_form()
            return
        if self.path == "/api/kaspi/waybills/merge":
            self._handle_kaspi_waybill_merge()
            return
        if self.path == "/api/kaspi/pricing/state":
            self._handle_kaspi_pricing_state()
            return
        if self.path == "/api/kaspi/pricing/import":
            self._handle_kaspi_pricing_import()
            return
        if self.path == "/api/kaspi/pricing/save":
            self._handle_kaspi_pricing_save()
            return
        if self.path == "/api/kaspi/pricing/group-assign":
            self._handle_kaspi_pricing_group_assign()
            return
        if self.path == "/api/kaspi/pricing/group-delete":
            self._handle_kaspi_pricing_group_delete()
            return
        if self.path == "/api/kaspi/pricing/group-remove-items":
            self._handle_kaspi_pricing_group_remove_items()
            return
        if self.path == "/api/kaspi/pricing/bulk-rules":
            self._handle_kaspi_pricing_bulk_rules()
            return
        if self.path == "/api/kaspi/pricing/reprice":
            self._handle_kaspi_pricing_reprice()
            return
        if self.path == "/api/kaspi/pricing/feed/build":
            self._handle_kaspi_pricing_feed_build()
            return
        if self.path == "/api/kaspi/pricing/auto/status":
            self._handle_kaspi_pricing_auto_status()
            return
        if self.path == "/api/kaspi/pricing/auto/start":
            self._handle_kaspi_pricing_auto_start()
            return
        if self.path == "/api/kaspi/pricing/auto/stop":
            self._handle_kaspi_pricing_auto_stop()
            return
        if self.path == "/api/kaspi/pricing/auto/run-now":
            self._handle_kaspi_pricing_auto_run_now()
            return
        if self.path == "/api/kaspi/pricing/cabinet/status":
            self._handle_kaspi_pricing_cabinet_status()
            return
        if self.path == "/api/kaspi/pricing/cabinet/auth-start":
            self._handle_kaspi_pricing_cabinet_auth_start()
            return
        if self.path == "/api/kaspi/pricing/push/status":
            self._handle_kaspi_pricing_push_status()
            return
        if self.path == "/api/kaspi/pricing/push/preview":
            self._handle_kaspi_pricing_push_preview()
            return
        if self.path == "/api/kaspi/pricing/push/start":
            self._handle_kaspi_pricing_push_start()
            return

        self._send_json(
            HTTPStatus.NOT_FOUND,
            {"error": "not_found", "message": "Route not found."},
        )

    def _handle_pipeline_preview(self) -> None:
        try:
            payload = self._read_json_body()
            preview = build_pipeline_preview(payload.get("url", ""))
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except PipelineValidationError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, preview)

    def _handle_text_generation(self) -> None:
        source_bundle = None
        try:
            payload = self._read_json_body()
            characteristics_text = str(payload.get("characteristicsText", "")).strip()
            source_title = str(payload.get("sourceTitle", "")).strip()
            raw_url = str(payload.get("url", "")).strip()
            fallback_to_local = payload.get("fallbackToLocal", True) is not False
            if not characteristics_text and not raw_url:
                self._send_json(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    {
                        "error": "invalid_input",
                        "message": "Нужны характеристики товара для генерации текста.",
                    },
                )
                return
            if raw_url:
                source_bundle = resolve_source_bundle(raw_url)
                source_bundle = apply_characteristics_override(source_bundle, characteristics_text)
            if source_bundle:
                generated = generate_text_from_source_bundle(
                    source_bundle,
                    source_title=source_title,
                    characteristics_text=characteristics_text,
                    fallback_to_local=fallback_to_local,
                )
            else:
                generated = generate_product_copy(
                    source_title,
                    characteristics_text,
                    str(payload.get("sourceDescription", "")).strip(),
                )
                generated["status"] = "generated"
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (PipelineValidationError, WBSourceError) as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except ConfigError as exc:
            if fallback_to_local and source_bundle:
                self._send_json(HTTPStatus.OK, build_local_text_fallback(source_bundle))
                return
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except AIRequestError as exc:
            if fallback_to_local and source_bundle:
                self._send_json(
                    HTTPStatus.OK,
                    build_local_text_fallback(source_bundle, str(exc)),
                )
                return
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "upstream_error", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, generated)

    def _handle_wb_source_resolve(self) -> None:
        try:
            payload = self._read_json_body()
            bundle = resolve_source_bundle(payload.get("url", ""))
            bundle = apply_characteristics_override(
                bundle, str(payload.get("characteristicsText", "")).strip()
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (PipelineValidationError, WBSourceError) as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except WBRequestError as exc:
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "upstream_error", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, bundle)

    def _handle_wb_draft_build(self) -> None:
        try:
            payload = self._read_json_body()
            draft = build_draft(
                payload.get("url", ""),
                payload.get("overrides"),
                str(payload.get("characteristicsText", "")).strip(),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (PipelineValidationError, WBSourceError) as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except WBRequestError as exc:
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "upstream_error", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, draft)

    def _handle_wb_publish(self) -> None:
        try:
            payload = self._read_json_body()
            result = publish_draft_to_wb(
                str(payload.get("url", "")).strip(),
                overrides_payload=payload.get("overrides"),
                characteristics_text=str(payload.get("characteristicsText", "")).strip(),
                design_brief=str(payload.get("designBrief", "")).strip(),
                generated_image_payload=payload.get("generatedImage"),
                generated_text_payload=payload.get("generatedText"),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (PipelineValidationError, WBSourceError, ValueError) as exc:
            append_workflow_log(
                {
                    "workflow": "wb_publish",
                    "input": str((locals().get("payload") or {}).get("url", "")).strip(),
                    "status": "invalid_input",
                    "message": str(exc),
                }
            )
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except (WBRequestError, ConfigError) as exc:
            append_workflow_log(
                {
                    "workflow": "wb_publish",
                    "input": str((locals().get("payload") or {}).get("url", "")).strip(),
                    "status": "upstream_error",
                    "message": str(exc),
                }
            )
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "upstream_error", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_workflow_history_item(self) -> None:
        try:
            payload = self._read_json_body()
            saved_at = str(payload.get("savedAt", "")).strip()
            if not saved_at:
                self._send_json(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    {
                        "error": "invalid_input",
                        "message": "Нужен savedAt для чтения сохраненной цепочки.",
                    },
                )
                return
            item = read_workflow_history_item(saved_at)
            if not item:
                self._send_json(
                    HTTPStatus.NOT_FOUND,
                    {
                        "error": "not_found",
                        "message": "Сохраненная цепочка не найдена.",
                    },
                )
                return
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return

        self._send_json(HTTPStatus.OK, item)

    def _handle_image_generation(self) -> None:
        try:
            payload = self._read_json_body()
            image_base64 = str(payload.get("imageBase64", "")).strip()
            mime_type = str(payload.get("mimeType", "")).strip()
            design_brief = str(payload.get("designBrief", "")).strip()
            raw_url = str(payload.get("url", "")).strip()
            photo_index = int(payload.get("photoIndex", 1) or 1)
            force_refresh = payload.get("forceRefresh", False) is True
            mode = str(payload.get("mode", "batch")).strip().lower()
            if not image_base64 or not mime_type:
                if not raw_url:
                    self._send_json(
                        HTTPStatus.UNPROCESSABLE_ENTITY,
                        {
                            "error": "invalid_input",
                            "message": "Нужно передать изображение товара или ссылку на карточку WB.",
                        },
                        )
                    return
            if raw_url and not image_base64 and not mime_type:
                source_bundle = resolve_source_bundle(raw_url)
                if mode == "single":
                    source_photo = fetch_source_photo_asset_from_source(
                        source_bundle["source"],
                        photo_index,
                    )
                    generated = generate_image_with_fallback(
                        raw_url,
                        design_brief,
                        photo_index=photo_index,
                        image_base64=source_photo["data"],
                        mime_type=source_photo["mimeType"],
                        source_photo=source_photo,
                        fallback_to_source=True,
                        force_refresh=force_refresh,
                    )
                else:
                    generated = generate_image_set_with_fallback(
                        raw_url,
                        design_brief,
                        source_bundle["source"],
                        fallback_to_source=True,
                        force_refresh=force_refresh,
                    )
            else:
                generated = generate_image_with_fallback(
                    raw_url,
                    design_brief,
                    photo_index=photo_index,
                    image_base64=image_base64,
                    mime_type=mime_type,
                    fallback_to_source=True,
                    force_refresh=force_refresh,
                )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (PipelineValidationError, WBSourceError, ValueError) as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except ConfigError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except AIRequestError as exc:
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "upstream_error", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, generated)

    def _handle_design_collage_generate(self) -> None:
        try:
            payload = self._read_json_body()
            result = generate_design_collage(
                list(payload.get("files") or []),
                product_name=str(payload.get("productName", "")).strip(),
                design_brief=str(payload.get("designBrief", "")).strip(),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (DesignCollageError, ConfigError) as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except AIRequestError as exc:
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "upstream_error", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_workflow_autorun(self) -> None:
        raw_input = ""
        try:
            payload = self._read_json_body()
            raw_input = str(payload.get("url", "")).strip()
            result = run_autorun_workflow(
                raw_input,
                overrides_payload=payload.get("overrides"),
                photo_index=int(payload.get("photoIndex", 1) or 1),
                design_brief=str(payload.get("designBrief", "")).strip(),
                characteristics_text=str(payload.get("characteristicsText", "")).strip(),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (PipelineValidationError, WBSourceError, ValueError) as exc:
            append_workflow_log(
                {
                    "workflow": "autorun",
                    "input": raw_input,
                    "status": "failed",
                    "stage": "input",
                    "error": str(exc),
                }
            )
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except (WBRequestError, ConfigError, AIRequestError) as exc:
            append_workflow_log(
                {
                    "workflow": "autorun",
                    "input": raw_input,
                    "status": "failed",
                    "stage": "upstream",
                    "error": str(exc),
                }
            )
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "upstream_error", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_auto_queue_start(self) -> None:
        try:
            payload = self._read_json_body()
            urls = payload.get("urls") or []
            if not isinstance(urls, list):
                self._send_json(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    {
                        "error": "invalid_input",
                        "message": "Поле urls должно быть массивом ссылок.",
                    },
                )
                return
            result = start_auto_queue(
                urls,
                design_brief=str(payload.get("designBrief", "")).strip(),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except ValueError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_auto_queue_status(self) -> None:
        try:
            payload = self._read_json_body()
            job_id = str(payload.get("jobId", "")).strip()
            if not job_id:
                self._send_json(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    {
                        "error": "invalid_input",
                        "message": "Нужен jobId для чтения статуса очереди.",
                    },
                )
                return
            result = get_auto_queue_job(job_id)
            if not result:
                self._send_json(
                    HTTPStatus.NOT_FOUND,
                    {
                        "error": "not_found",
                        "message": "Очередь не найдена.",
                    },
                )
                return
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_auto_discovery_start(self) -> None:
        try:
            payload = self._read_json_body()
            category = str(payload.get("category", "both")).strip()
            limit = int(payload.get("limit", 10) or 10)
            result = start_auto_discovery_queue(
                category=category,
                limit=limit,
                design_brief=str(payload.get("designBrief", "")).strip(),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (TypeError, ValueError, AutoDiscoveryError) as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_waybill_orders(self) -> None:
        try:
            payload = self._read_json_body()
            result = list_kaspi_waybill_orders(
                stage=str(payload.get("stage", "packaging")).strip(),
                city_query=str(payload.get("cityQuery", "")).strip(),
                order_query=str(payload.get("orderQuery", "")).strip(),
                product_query=str(payload.get("productQuery", "")).strip(),
                include_products=payload.get("includeProducts", True) is not False,
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (KaspiWaybillError, ConfigError) as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_waybill_form(self) -> None:
        try:
            payload = self._read_json_body()
            updates = payload.get("orderUpdates") or []
            result = form_kaspi_waybills(updates)
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (KaspiWaybillError, ConfigError) as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_waybill_file(self, raw_query: str) -> None:
        query = parse_qs(raw_query, keep_blank_values=False)
        waybill_url = str((query.get("url") or [""])[0]).strip()
        if not waybill_url:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": "Нужна ссылка на накладную."},
            )
            return
        try:
            payload, filename = download_kaspi_waybill_pdf(waybill_url)
        except (KaspiWaybillError, ConfigError) as exc:
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "upstream_error", "message": str(exc)},
            )
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Content-Disposition", f'inline; filename="{filename}"')
        self.end_headers()
        self.wfile.write(payload)

    def _handle_kaspi_waybill_merge(self) -> None:
        try:
            payload = self._read_json_body()
            merged_pdf, filename = merge_kaspi_waybill_pdfs(payload.get("waybillUrls") or [])
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except (KaspiWaybillError, ConfigError) as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(len(merged_pdf)))
        self.send_header("Content-Disposition", f'inline; filename="{filename}"')
        self.end_headers()
        self.wfile.write(merged_pdf)

    def _handle_kaspi_pricing_state(self) -> None:
        try:
            payload = self._read_json_body()
            result = list_kaspi_pricing_products(
                group_query=str(payload.get("groupQuery", "")).strip(),
                search_query=str(payload.get("searchQuery", "")).strip(),
                **_kaspi_pricing_include_items_kwargs(payload),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_import(self) -> None:
        try:
            payload = self._read_json_body()
            result = import_kaspi_pricing_catalog(
                str(payload.get("xmlText", "")).strip(),
                **_kaspi_pricing_include_items_kwargs(payload),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_save(self) -> None:
        try:
            payload = self._read_json_body()
            result = save_kaspi_pricing_products(
                payload.get("items") or [],
                group_query=str(payload.get("groupQuery", "")).strip(),
                search_query=str(payload.get("searchQuery", "")).strip(),
                **_kaspi_pricing_include_items_kwargs(payload),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_group_assign(self) -> None:
        try:
            payload = self._read_json_body()
            result = assign_kaspi_pricing_group(
                str(payload.get("groupName", "")).strip(),
                payload.get("skuText", ""),
                group_query=str(payload.get("groupQuery", "")).strip(),
                search_query=str(payload.get("searchQuery", "")).strip(),
                **_kaspi_pricing_include_items_kwargs(payload),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_group_delete(self) -> None:
        try:
            payload = self._read_json_body()
            result = delete_kaspi_pricing_group(
                str(payload.get("groupName", "")).strip(),
                **_kaspi_pricing_include_items_kwargs(payload),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_group_remove_items(self) -> None:
        try:
            payload = self._read_json_body()
            result = remove_kaspi_pricing_group_items(
                str(payload.get("groupName", "")).strip(),
                payload.get("skus") or payload.get("skuText") or payload.get("sku") or "",
                **_kaspi_pricing_include_items_kwargs(payload),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_bulk_rules(self) -> None:
        try:
            payload = self._read_json_body()
            enabled_value = payload.get("enabled")
            result = apply_kaspi_pricing_bulk_rules(
                group_query=str(payload.get("groupQuery", "")).strip(),
                search_query=str(payload.get("searchQuery", "")).strip(),
                enabled=enabled_value if isinstance(enabled_value, bool) else None,
                min_price=payload.get("minPrice"),
                max_price=payload.get("maxPrice"),
                step=payload.get("step"),
                **_kaspi_pricing_include_items_kwargs(payload),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_reprice(self) -> None:
        try:
            payload = self._read_json_body()
            result = refresh_kaspi_pricing_market_snapshot(
                group_query=str(payload.get("groupQuery", "")).strip(),
                search_query=str(payload.get("searchQuery", "")).strip(),
                **_kaspi_pricing_include_items_kwargs(payload),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_feed_build(self) -> None:
        try:
            self._read_json_body()
            result = build_kaspi_pricing_feed()
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_auto_status(self) -> None:
        self._send_json(HTTPStatus.OK, get_kaspi_pricing_auto_status())

    def _handle_kaspi_pricing_auto_start(self) -> None:
        try:
            payload = self._read_json_body()
            result = start_kaspi_pricing_auto_cycle(
                group_query=str(payload.get("groupQuery", "")).strip(),
                interval_minutes=payload.get("intervalMinutes", 15),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_auto_stop(self) -> None:
        try:
            self._read_json_body()
            result = stop_kaspi_pricing_auto_cycle()
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_auto_run_now(self) -> None:
        try:
            payload = self._read_json_body()
            result = run_kaspi_pricing_auto_cycle_now(
                group_query=str(payload.get("groupQuery", "")).strip(),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_cabinet_status(self) -> None:
        self._send_json(HTTPStatus.OK, get_kaspi_pricing_cabinet_status())

    def _handle_kaspi_pricing_cabinet_auth_start(self) -> None:
        try:
            self._read_json_body()
            result = start_kaspi_pricing_cabinet_authorization()
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingCabinetError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_push_status(self) -> None:
        self._send_json(HTTPStatus.OK, get_kaspi_pricing_push_status())

    def _handle_kaspi_pricing_push_preview(self) -> None:
        try:
            payload = self._read_json_body()
            result = preview_kaspi_pricing_push(
                group_query=str(payload.get("groupQuery", "")).strip(),
                search_query=str(payload.get("searchQuery", "")).strip(),
                max_items=payload.get("maxItems", 200),
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingPushError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_push_start(self) -> None:
        try:
            payload = self._read_json_body()
            result = start_kaspi_pricing_push(
                group_query=str(payload.get("groupQuery", "")).strip(),
                search_query=str(payload.get("searchQuery", "")).strip(),
                max_items=payload.get("maxItems", 200),
                confirm=payload.get("confirm") is True,
            )
        except json.JSONDecodeError:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid_json", "message": "Body must be valid JSON."},
            )
            return
        except KaspiPricingPushError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, result)

    def _handle_kaspi_pricing_feed(self) -> None:
        try:
            payload = get_kaspi_pricing_feed_bytes()
        except KaspiPricingError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/xml; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Content-Disposition", 'inline; filename="kaspi_pricefeed.xml"')
        self.end_headers()
        self.wfile.write(payload)

    def _handle_design_collage_file(self, filename: str, raw_query: str = "") -> None:
        try:
            payload, mime_type, safe_filename = get_design_collage_file(filename)
        except DesignCollageError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except FileNotFoundError:
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": "not_found", "message": "Файл коллажа не найден."},
            )
            return

        query = parse_qs(raw_query or "")
        download_flag = str((query.get("download") or [""])[0]).strip().lower()
        disposition = "attachment" if download_flag in {"1", "true", "yes"} else "inline"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Content-Disposition", f'{disposition}; filename="{safe_filename}"')
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _read_json_body(self) -> dict[str, Any]:
        content_length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(content_length) if content_length else b"{}"
        parsed = json.loads(body.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise json.JSONDecodeError("JSON body must be an object.", "", 0)
        return parsed

    def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _send_file(self, path: Path) -> None:
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header(
            "Content-Type",
            CONTENT_TYPES.get(path.suffix, "application/octet-stream"),
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _config_status(self) -> dict[str, Any]:
        config = load_config()
        active_text_model = (
            config.gemini_text_model
            if config.text_provider == "gemini"
            else config.openai_text_model
        )
        return {
            "textProvider": config.text_provider,
            "textModel": active_text_model,
            "openaiConfigured": bool(config.openai_api_key),
            "openaiModel": config.openai_text_model,
            "geminiConfigured": bool(config.gemini_api_key),
            "geminiTextModel": config.gemini_text_model,
            "geminiModel": config.gemini_image_model,
            "imageModel": config.gemini_image_model,
            "wbConfigured": bool(config.wb_api_token),
            "kaspiConfigured": bool(config.kaspi_api_token),
            "telegramPricingBotEnabled": config.kaspi_pricing_telegram_enabled,
            "telegramConfigured": bool(config.telegram_bot_token and config.telegram_chat_ids),
        }

    def _handle_wb_status(self) -> None:
        try:
            status = fetch_wb_status()
        except ConfigError as exc:
            self._send_json(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"error": "invalid_input", "message": str(exc)},
            )
            return
        except WBRequestError as exc:
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "upstream_error", "message": str(exc)},
            )
            return

        self._send_json(HTTPStatus.OK, status)


def run(host: str = "127.0.0.1", port: int = 8000) -> None:
    server = ThreadingHTTPServer((host, port), AppHandler)
    restore_kaspi_pricing_auto_cycle_if_configured()
    start_kaspi_pricing_telegram_bot_if_configured()
    print(f"Serving on http://{host}:{port}")
    try:
        server.serve_forever()
    finally:
        stop_kaspi_pricing_telegram_bot()


if __name__ == "__main__":
    run()
