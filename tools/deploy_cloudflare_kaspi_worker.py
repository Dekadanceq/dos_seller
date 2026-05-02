from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request


ROOT_DIR = Path(__file__).resolve().parent.parent
WORKER_SOURCE_PATH = ROOT_DIR / "cloudflare" / "kaspi-demping-worker" / "index.js"
OUTPUT_CONFIG_PATH = ROOT_DIR / "output" / "cloudflare_kaspi_worker.json"
DEFAULT_SCRIPT_NAME = "dos-seller-kaspi-demping"
DEFAULT_KV_TITLE = "dos_seller_kaspi_demping_state"
DEFAULT_SUBDOMAIN = "dos-seller-madi"
DEFAULT_CRON = "*/5 * * * *"


class CloudflareDeployError(RuntimeError):
    pass


def main() -> int:
    api_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not api_token:
        raise CloudflareDeployError("Set CLOUDFLARE_API_TOKEN before deploy.")

    script_name = os.environ.get("CLOUDFLARE_WORKER_NAME", DEFAULT_SCRIPT_NAME).strip()
    kv_title = os.environ.get("CLOUDFLARE_KV_TITLE", DEFAULT_KV_TITLE).strip()
    subdomain = os.environ.get("CLOUDFLARE_WORKERS_SUBDOMAIN", DEFAULT_SUBDOMAIN).strip()
    cron = os.environ.get("CLOUDFLARE_WORKER_CRON", DEFAULT_CRON).strip()
    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip() or discover_account_id(api_token)

    ensure_workers_subdomain(api_token, account_id, subdomain)
    namespace_id = ensure_kv_namespace(api_token, account_id, kv_title)
    admin_token = load_or_create_admin_token()
    upload_worker(api_token, account_id, script_name, namespace_id, admin_token)
    enable_workers_dev(api_token, account_id, script_name)
    configure_cron(api_token, account_id, script_name, cron)

    worker_url = f"https://{script_name}.{subdomain}.workers.dev"
    OUTPUT_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_CONFIG_PATH.write_text(
        json.dumps(
            {
                "accountId": account_id,
                "scriptName": script_name,
                "kvNamespaceTitle": kv_title,
                "kvNamespaceId": namespace_id,
                "workerUrl": worker_url,
                "adminToken": admin_token,
                "cron": cron,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(json.dumps({"workerUrl": worker_url, "configPath": str(OUTPUT_CONFIG_PATH)}, ensure_ascii=False))
    return 0


def discover_account_id(api_token: str) -> str:
    payload = api_request(api_token, "GET", "/accounts")
    accounts = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(accounts, list) or not accounts:
        raise CloudflareDeployError("Cloudflare account not found for token.")
    if len(accounts) > 1:
        raise CloudflareDeployError("Multiple Cloudflare accounts found. Set CLOUDFLARE_ACCOUNT_ID.")
    account_id = str(accounts[0].get("id") or "").strip()
    if not account_id:
        raise CloudflareDeployError("Cloudflare account id is empty.")
    return account_id


def ensure_workers_subdomain(api_token: str, account_id: str, subdomain: str) -> None:
    try:
        api_request(api_token, "GET", f"/accounts/{account_id}/workers/subdomain")
        return
    except CloudflareDeployError:
        pass
    api_request(
        api_token,
        "PUT",
        f"/accounts/{account_id}/workers/subdomain",
        {"subdomain": subdomain},
    )


def ensure_kv_namespace(api_token: str, account_id: str, title: str) -> str:
    payload = api_request(
        api_token,
        "GET",
        f"/accounts/{account_id}/storage/kv/namespaces?per_page=100",
    )
    namespaces = payload.get("result") if isinstance(payload, dict) else None
    if isinstance(namespaces, list):
        for namespace in namespaces:
            if namespace.get("title") == title and namespace.get("id"):
                return str(namespace["id"])
    created = api_request(
        api_token,
        "POST",
        f"/accounts/{account_id}/storage/kv/namespaces",
        {"title": title},
    )
    namespace_id = str((created.get("result") or {}).get("id") or "").strip()
    if not namespace_id:
        raise CloudflareDeployError("Cloudflare did not return KV namespace id.")
    return namespace_id


def load_or_create_admin_token() -> str:
    if OUTPUT_CONFIG_PATH.exists():
        try:
            existing = json.loads(OUTPUT_CONFIG_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = {}
        value = str(existing.get("adminToken") or "").strip()
        if value:
            return value
    return secrets.token_urlsafe(32)


def upload_worker(
    api_token: str,
    account_id: str,
    script_name: str,
    namespace_id: str,
    admin_token: str,
) -> None:
    source = WORKER_SOURCE_PATH.read_text(encoding="utf-8")
    bindings = [
        {"type": "kv_namespace", "name": "STATE", "namespace_id": namespace_id},
        {"type": "plain_text", "name": "ADMIN_TOKEN", "text": admin_token},
    ]
    telegram_bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_chat_ids = os.environ.get("TELEGRAM_CHAT_IDS", "").strip()
    if telegram_bot_token:
        bindings.append({"type": "plain_text", "name": "TELEGRAM_BOT_TOKEN", "text": telegram_bot_token})
    if telegram_chat_ids:
        bindings.append({"type": "plain_text", "name": "TELEGRAM_CHAT_IDS", "text": telegram_chat_ids})
    metadata = {
        "main_module": "index.js",
        "compatibility_date": "2025-01-01",
        "bindings": bindings,
    }
    fields = [
        ("metadata", None, "application/json", json.dumps(metadata, ensure_ascii=False).encode("utf-8")),
        ("index.js", "index.js", "application/javascript+module", source.encode("utf-8")),
    ]
    body, content_type = encode_multipart(fields)
    api_request(
        api_token,
        "PUT",
        f"/accounts/{account_id}/workers/scripts/{urllib.parse.quote(script_name)}",
        raw_body=body,
        content_type=content_type,
    )


def enable_workers_dev(api_token: str, account_id: str, script_name: str) -> None:
    api_request(
        api_token,
        "POST",
        f"/accounts/{account_id}/workers/scripts/{urllib.parse.quote(script_name)}/subdomain",
        {"enabled": True, "previews_enabled": True},
    )


def configure_cron(api_token: str, account_id: str, script_name: str, cron: str) -> None:
    schedules: list[dict[str, str]] = [{"cron": cron}] if cron else []
    api_request(
        api_token,
        "PUT",
        f"/accounts/{account_id}/workers/scripts/{urllib.parse.quote(script_name)}/schedules",
        schedules,
    )


def api_request(
    api_token: str,
    method: str,
    path: str,
    payload: object | None = None,
    *,
    raw_body: bytes | None = None,
    content_type: str = "application/json",
) -> dict[str, object]:
    url = f"https://api.cloudflare.com/client/v4{path}"
    data = raw_body
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": content_type,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            response_payload = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise CloudflareDeployError(f"Cloudflare API HTTP {exc.code} for {method} {path}: {body}") from exc
    except urllib.error.URLError as exc:
        raise CloudflareDeployError(f"Cloudflare API request failed: {exc.reason}") from exc

    try:
        decoded = json.loads(response_payload) if response_payload else {}
    except json.JSONDecodeError as exc:
        raise CloudflareDeployError(f"Cloudflare API returned invalid JSON for {method} {path}.") from exc
    if isinstance(decoded, dict) and decoded.get("success") is False:
        raise CloudflareDeployError(f"Cloudflare API rejected {method} {path}: {decoded}")
    return decoded


def encode_multipart(fields: list[tuple[str, str | None, str, bytes]]) -> tuple[bytes, str]:
    boundary = f"----dosSeller{secrets.token_hex(16)}"
    chunks: list[bytes] = []
    for name, filename, content_type, content in fields:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        disposition = f'Content-Disposition: form-data; name="{name}"'
        if filename:
            disposition += f'; filename="{filename}"'
        chunks.append(f"{disposition}\r\n".encode("utf-8"))
        chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
        chunks.append(content)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except CloudflareDeployError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
