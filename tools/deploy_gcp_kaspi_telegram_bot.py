from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


ROOT_DIR = Path(__file__).resolve().parent.parent
LOCAL_ENV_PATH = ROOT_DIR / ".env.local"
LOCAL_STATE_PATH = ROOT_DIR / "output" / "kaspi_pricing_state.json"
LOCAL_ORDER_STATE_PATH = ROOT_DIR / "output" / "kaspi_order_notifications_state.json"
CLOUDFLARE_CONFIG_PATH = ROOT_DIR / "output" / "cloudflare_kaspi_worker.json"
DEFAULT_REMOTE_HOST = "34.172.196.221"
DEFAULT_REMOTE_USER = "madi_tashmetov"
DEFAULT_KEY_PATH = Path.home() / ".ssh" / "dos_seller_gcp"
DEFAULT_REMOTE_DIR = "/home/madi_tashmetov/dos_seller_cloud"


class GcpKaspiTelegramDeployError(RuntimeError):
    pass


def main() -> int:
    host = os.environ.get("GCP_KASPI_HOST", DEFAULT_REMOTE_HOST).strip()
    user = os.environ.get("GCP_KASPI_USER", DEFAULT_REMOTE_USER).strip()
    key_path = Path(os.environ.get("GCP_KASPI_KEY", str(DEFAULT_KEY_PATH))).expanduser()
    remote_dir = os.environ.get("GCP_KASPI_REMOTE_DIR", DEFAULT_REMOTE_DIR).strip()
    worker_config = load_worker_config()
    local_env = read_local_env()
    require_local_value(local_env, "KASPI_API_TOKEN")
    require_local_value(local_env, "TELEGRAM_BOT_TOKEN")
    require_local_value(local_env, "TELEGRAM_CHAT_IDS")
    if not LOCAL_STATE_PATH.exists():
        raise GcpKaspiTelegramDeployError(f"Local pricing state not found: {LOCAL_STATE_PATH}")

    ssh = ssh_base(key_path, user, host)
    run(ssh + [f"mkdir -p {shell_quote(remote_dir)}/output"])
    run(scp_base(key_path) + ["-r", str(ROOT_DIR / "backend"), f"{user}@{host}:{remote_dir}/"])
    run(scp_base(key_path) + ["-r", str(ROOT_DIR / "tools"), f"{user}@{host}:{remote_dir}/"])
    run(scp_base(key_path) + [str(LOCAL_STATE_PATH), f"{user}@{host}:{remote_dir}/output/kaspi_pricing_state.json"])
    if LOCAL_ORDER_STATE_PATH.exists():
        run(
            scp_base(key_path)
            + [
                str(LOCAL_ORDER_STATE_PATH),
                f"{user}@{host}:{remote_dir}/output/kaspi_order_notifications_state.json",
            ]
        )
    env_lines = build_env_lines(local_env, worker_config)
    run(
        ssh
        + [
            "cat > "
            + shell_quote(f"{remote_dir}/cloud_bot.env")
            + " <<'EOF'\n"
            + "\n".join(env_lines)
            + "\nEOF\n"
            + f"chmod 600 {shell_quote(f'{remote_dir}/cloud_bot.env')}"
        ]
    )
    configure_runner(ssh, remote_dir)
    print(
        json.dumps(
            {
                "status": "started",
                "remoteDir": remote_dir,
                "feedUrl": worker_config["feedUrl"],
                "mode": "telegram-cloud-feed",
            },
            ensure_ascii=False,
        )
    )
    return 0


def build_env_lines(local_env: dict[str, str], worker_config: dict[str, str]) -> list[str]:
    values = {
        "KASPI_API_TOKEN": local_env["KASPI_API_TOKEN"],
        "TELEGRAM_BOT_TOKEN": local_env["TELEGRAM_BOT_TOKEN"],
        "TELEGRAM_CHAT_IDS": local_env["TELEGRAM_CHAT_IDS"],
        "KASPI_PRICING_TELEGRAM_ENABLED": "true",
        "KASPI_PRICING_CLOUD_FEED_MODE": local_env.get(
            "KASPI_PRICING_CLOUD_FEED_MODE",
            "false",
        ),
        "KASPI_SELLER_HTTP_AUTH_ENABLED": local_env.get(
            "KASPI_SELLER_HTTP_AUTH_ENABLED",
            "true",
        ),
        "KASPI_PRICING_CLOUD_FEED_URL": worker_config["feedUrl"],
        "KASPI_CLOUD_MIRROR_WORKER_URL": worker_config["workerUrl"],
        "KASPI_CLOUD_MIRROR_WORKER_TOKEN": worker_config["adminToken"],
        "KASPI_API_PROXY_URL": f"{worker_config['workerUrl']}/kaspi-api",
        "KASPI_API_PROXY_TOKEN": worker_config["adminToken"],
        "KASPI_API_TIMEOUT_SECONDS": local_env.get("KASPI_API_TIMEOUT_SECONDS", "45"),
        "KASPI_PAGE_SIZE": local_env.get("KASPI_PAGE_SIZE", "50"),
        "KASPI_ORDER_NOTIFICATION_LOOKBACK_DAYS": local_env.get(
            "KASPI_ORDER_NOTIFICATION_LOOKBACK_DAYS",
            "1",
        ),
    }
    return [f"{key}={quote_env(value)}" for key, value in values.items()]


def configure_runner(ssh: list[str], remote_dir: str) -> None:
    script_path = f"{remote_dir.rstrip('/')}/run_kaspi_cloud_telegram_bot.sh"
    loop_path = f"{remote_dir.rstrip('/')}/run_kaspi_cloud_telegram_bot_loop.sh"
    pid_path = f"{remote_dir.rstrip('/')}/output/telegram_bot.pid"
    old_agent_pid_path = f"{remote_dir.rstrip('/')}/output/runner.pid"
    service_name = "dos-seller-kaspi-telegram.service"
    run(
        ssh
        + [
            "cat > "
            + shell_quote(script_path)
            + " <<'EOF'\n"
            + "#!/bin/sh\n"
            + "set -a\n"
            + f". {shell_quote(remote_dir)}/cloud_bot.env\n"
            + "set +a\n"
            + f"cd {shell_quote(remote_dir)} || exit 1\n"
            + "mkdir -p output\n"
            + "/usr/bin/python3 tools/kaspi_cloud_telegram_runner.py >> output/telegram_bot.log 2>&1\n"
            + "EOF\n"
            + f"chmod +x {shell_quote(script_path)}\n"
            + "cat > "
            + shell_quote(loop_path)
            + " <<'EOF'\n"
            + "#!/bin/sh\n"
            + "while true\n"
            + "do\n"
            + f"  {shell_quote(script_path)}\n"
            + "  sleep 5\n"
            + "done\n"
            + "EOF\n"
            + f"chmod +x {shell_quote(loop_path)}\n"
            + f"if [ -f {shell_quote(old_agent_pid_path)} ]; then kill $(cat {shell_quote(old_agent_pid_path)}) 2>/dev/null || true; rm -f {shell_quote(old_agent_pid_path)}; fi\n"
            + f"if [ -f {shell_quote(pid_path)} ]; then old_pid=$(cat {shell_quote(pid_path)}); pkill -P \"$old_pid\" 2>/dev/null || true; kill \"$old_pid\" 2>/dev/null || true; rm -f {shell_quote(pid_path)}; fi\n"
            + "current_pid=$$\n"
            + "old_runner_pids=$(ps -eo pid=,args= | awk -v self=\"$current_pid\" '$1 != self && $0 ~ /tools\\/kaspi_cloud_telegram_runner\\.py/ {print $1}')\n"
            + "if [ -n \"$old_runner_pids\" ]; then kill $old_runner_pids 2>/dev/null || true; sleep 1; fi\n"
            + "if command -v systemctl >/dev/null 2>&1; then\n"
            + "  mkdir -p \"$HOME/.config/systemd/user\"\n"
            + f"  cat > \"$HOME/.config/systemd/user/{service_name}\" <<'EOF'\n"
            + "[Unit]\n"
            + "Description=dos_seller Kaspi Telegram bot\n"
            + "After=network-online.target\n"
            + "\n"
            + "[Service]\n"
            + "Type=simple\n"
            + f"EnvironmentFile={remote_dir}/cloud_bot.env\n"
            + f"WorkingDirectory={remote_dir}\n"
            + f"ExecStartPre=/bin/mkdir -p {remote_dir}/output\n"
            + "ExecStart=/usr/bin/python3 tools/kaspi_cloud_telegram_runner.py\n"
            + "Restart=always\n"
            + "RestartSec=5\n"
            + f"StandardOutput=append:{remote_dir}/output/telegram_bot.log\n"
            + f"StandardError=append:{remote_dir}/output/telegram_bot.log\n"
            + "\n"
            + "[Install]\n"
            + "WantedBy=default.target\n"
            + "EOF\n"
            + "  if systemctl --user daemon-reload >/dev/null 2>&1; then\n"
            + f"    systemctl --user enable {service_name} >/dev/null 2>&1 || true\n"
            + f"    if systemctl --user restart {service_name}; then\n"
            + "      exit 0\n"
            + "    fi\n"
            + "  fi\n"
            + "fi\n"
            + f"nohup {shell_quote(loop_path)} >> {shell_quote(remote_dir)}/output/telegram_runner.log 2>&1 & "
            + f"echo $! > {shell_quote(pid_path)}"
        ]
    )


def load_worker_config() -> dict[str, str]:
    if not CLOUDFLARE_CONFIG_PATH.exists():
        raise GcpKaspiTelegramDeployError(f"Cloudflare config not found: {CLOUDFLARE_CONFIG_PATH}")
    payload = json.loads(CLOUDFLARE_CONFIG_PATH.read_text(encoding="utf-8"))
    worker_url = str(payload.get("workerUrl") or "").strip().rstrip("/")
    admin_token = str(payload.get("adminToken") or "").strip()
    if not worker_url or not admin_token:
        raise GcpKaspiTelegramDeployError("Cloudflare config is missing workerUrl/adminToken.")
    return {
        "workerUrl": worker_url,
        "adminToken": admin_token,
        "feedUrl": f"{worker_url}/feed.xml",
    }


def read_local_env() -> dict[str, str]:
    result: dict[str, str] = {}
    if not LOCAL_ENV_PATH.exists():
        return result
    for raw_line in LOCAL_ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip()
    return result


def require_local_value(values: dict[str, str], key: str) -> None:
    if not str(values.get(key) or "").strip():
        raise GcpKaspiTelegramDeployError(f"Missing {key} in .env.local.")


def ssh_base(key_path: Path, user: str, host: str) -> list[str]:
    return [
        "ssh",
        "-i",
        str(key_path),
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        f"{user}@{host}",
    ]


def scp_base(key_path: Path) -> list[str]:
    return [
        "scp",
        "-i",
        str(key_path),
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
    ]


def shell_quote(value: str) -> str:
    return "'" + str(value).replace("'", "'\"'\"'") + "'"


def quote_env(value: str) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def run(command: list[str]) -> None:
    completed = subprocess.run(command, cwd=ROOT_DIR, text=True, capture_output=True)
    if completed.returncode != 0:
        raise GcpKaspiTelegramDeployError(f"Command failed: {command[0]}\n{completed.stdout}\n{completed.stderr}")
    if completed.stdout.strip():
        print(completed.stdout.strip())


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except GcpKaspiTelegramDeployError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
