from __future__ import annotations

from pathlib import Path
import json
import os
import shutil
import subprocess
import sys


ROOT_DIR = Path(__file__).resolve().parent.parent
AGENT_PATH = ROOT_DIR / "tools" / "kaspi_cloud_agent.py"
LOCAL_STATE_PATH = ROOT_DIR / "output" / "kaspi_pricing_state.json"
GCP_CONFIG_PATH = ROOT_DIR / "output" / "gcp_kaspi_agent.json"
CLOUDFLARE_CONFIG_PATH = ROOT_DIR / "output" / "cloudflare_kaspi_worker.json"
DEFAULT_REMOTE_HOST = "34.172.196.221"
DEFAULT_REMOTE_USER = "madi_tashmetov"
DEFAULT_KEY_PATH = Path.home() / ".ssh" / "dos_seller_gcp"
DEFAULT_REMOTE_DIR = "/home/madi_tashmetov/dos_seller_cloud"
DEFAULT_PORT = 8080
DEFAULT_PUBLIC_PORT = 80


class GcpKaspiAgentDeployError(RuntimeError):
    pass


def main() -> int:
    host = os.environ.get("GCP_KASPI_HOST", DEFAULT_REMOTE_HOST).strip()
    user = os.environ.get("GCP_KASPI_USER", DEFAULT_REMOTE_USER).strip()
    key_path = Path(os.environ.get("GCP_KASPI_KEY", str(DEFAULT_KEY_PATH))).expanduser()
    remote_dir = os.environ.get("GCP_KASPI_REMOTE_DIR", DEFAULT_REMOTE_DIR).strip()
    port = int(os.environ.get("GCP_KASPI_PORT", str(DEFAULT_PORT)))
    admin_token = load_or_create_admin_token()
    worker_config = load_cloudflare_worker_config()
    public_url = os.environ.get(
        "GCP_KASPI_PUBLIC_URL",
        worker_config.get("workerUrl") or f"http://{host}",
    ).strip().rstrip("/")

    if not AGENT_PATH.exists():
        raise GcpKaspiAgentDeployError(f"Agent not found: {AGENT_PATH}")
    if not LOCAL_STATE_PATH.exists():
        raise GcpKaspiAgentDeployError(f"Local state not found: {LOCAL_STATE_PATH}")

    ssh = ssh_base(key_path, user, host)
    run(ssh + [f"mkdir -p {shell_quote(remote_dir)}/output"])
    run(scp_base(key_path) + [str(AGENT_PATH), f"{user}@{host}:{remote_dir}/kaspi_cloud_agent.py"])
    run(scp_base(key_path) + [str(LOCAL_STATE_PATH), f"{user}@{host}:{remote_dir}/state.json"])

    env_lines = build_env_lines(remote_dir, port, admin_token, worker_config)
    run(
        ssh
        + [
            "cat > "
            + shell_quote(f"{remote_dir}/agent.env")
            + " <<'EOF'\n"
            + "\n".join(env_lines)
            + "\nEOF"
        ]
    )
    use_sudo = remote_has_passwordless_sudo(ssh)
    if use_sudo:
        run(
            ssh
            + [
                "cat > /tmp/dos-seller-kaspi-agent.service <<'EOF'\n"
                + build_systemd_service(remote_dir)
                + "\nEOF\n"
                + "sudo mv /tmp/dos-seller-kaspi-agent.service /etc/systemd/system/dos-seller-kaspi-agent.service && "
                + "sudo systemctl daemon-reload && "
                + "sudo systemctl enable dos-seller-kaspi-agent.service && "
                + "sudo systemctl restart dos-seller-kaspi-agent.service"
            ]
        )
        if os.environ.get("GCP_KASPI_CONFIGURE_NGINX", "1").strip() != "0":
            run(
                ssh
                + [
                    "command -v nginx >/dev/null 2>&1 || "
                    "(sudo apt-get update && sudo apt-get install -y nginx); "
                    "cat > /tmp/dos-seller-kaspi-agent.nginx <<'EOF'\n"
                    + build_nginx_config(port)
                    + "\nEOF\n"
                    + "sudo mv /tmp/dos-seller-kaspi-agent.nginx /etc/nginx/sites-available/dos-seller-kaspi-agent && "
                    + "sudo ln -sf /etc/nginx/sites-available/dos-seller-kaspi-agent /etc/nginx/sites-enabled/dos-seller-kaspi-agent && "
                    + "sudo rm -f /etc/nginx/sites-enabled/default && "
                    + "sudo nginx -t && "
                    + "sudo systemctl enable nginx && "
                    + "sudo systemctl restart nginx"
                ]
            )
        mode = "systemd"
    else:
        configure_user_scheduler(ssh, remote_dir)
        mode = "user-scheduler"
    run(ssh + [f"cd {shell_quote(remote_dir)} && set -a && . ./agent.env && set +a && python3 kaspi_cloud_agent.py sync < state.json"])
    run(ssh + [f"cd {shell_quote(remote_dir)} && set -a && . ./agent.env && set +a && python3 kaspi_cloud_agent.py run-once"])

    GCP_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    GCP_CONFIG_PATH.write_text(
        json.dumps(
            {
                "host": host,
                "user": user,
                "keyPath": str(key_path),
                "remoteDir": remote_dir,
                "servicePort": port,
                "publicPort": DEFAULT_PUBLIC_PORT,
                "mode": mode,
                "workerUrl": public_url,
                "feedUrl": f"{public_url}/feed.xml",
                "statusUrl": f"{public_url}/status",
                "adminToken": admin_token,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(json.dumps({"workerUrl": public_url, "feedUrl": f"{public_url}/feed.xml"}, ensure_ascii=False))
    return 0


def build_env_lines(
    remote_dir: str,
    port: int,
    admin_token: str,
    worker_config: dict[str, str] | None = None,
) -> list[str]:
    values = {
        "HOST": "0.0.0.0",
        "PORT": str(port),
        "KASPI_CLOUD_DATA_DIR": remote_dir.rstrip("/") + "/output",
        "KASPI_CLOUD_INTERVAL_SECONDS": "300",
        "KASPI_CLOUD_TELEGRAM_STATUS_INTERVAL_SECONDS": "900",
        "KASPI_CLOUD_ADMIN_TOKEN": admin_token,
    }
    if worker_config:
        worker_url = str(worker_config.get("workerUrl") or "").strip()
        worker_admin_token = str(worker_config.get("adminToken") or "").strip()
        if worker_url and worker_admin_token:
            values["KASPI_CLOUD_MIRROR_WORKER_URL"] = worker_url
            values["KASPI_CLOUD_MIRROR_WORKER_TOKEN"] = worker_admin_token
    local_env = read_local_env()
    for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_IDS"):
        if local_env.get(key):
            values[key] = local_env[key]
    return [f"{key}={quote_env(value)}" for key, value in values.items()]


def load_cloudflare_worker_config() -> dict[str, str]:
    if not CLOUDFLARE_CONFIG_PATH.exists():
        return {}
    try:
        payload = json.loads(CLOUDFLARE_CONFIG_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return {
        "workerUrl": str(payload.get("workerUrl") or "").strip().rstrip("/"),
        "adminToken": str(payload.get("adminToken") or "").strip(),
    }


def remote_has_passwordless_sudo(ssh: list[str]) -> bool:
    completed = subprocess.run(
        ssh + ["sudo -n true"],
        cwd=ROOT_DIR,
        text=True,
        capture_output=True,
    )
    return completed.returncode == 0


def configure_user_scheduler(ssh: list[str], remote_dir: str) -> None:
    script_path = f"{remote_dir.rstrip('/')}/run_kaspi_cloud_agent.sh"
    loop_path = f"{remote_dir.rstrip('/')}/run_kaspi_cloud_agent_loop.sh"
    pid_path = f"{remote_dir.rstrip('/')}/output/runner.pid"
    run(
        ssh
        + [
            "cat > "
            + shell_quote(script_path)
            + " <<'EOF'\n"
            + "#!/bin/sh\n"
            + "set -a\n"
            + f". {shell_quote(remote_dir)}/agent.env\n"
            + "set +a\n"
            + f"cd {shell_quote(remote_dir)} || exit 1\n"
            + "mkdir -p output\n"
            + "/usr/bin/python3 kaspi_cloud_agent.py run-once >> output/cron.log 2>&1\n"
            + "EOF\n"
            + f"chmod +x {shell_quote(script_path)}\n"
            + "cat > "
            + shell_quote(loop_path)
            + " <<'EOF'\n"
            + "#!/bin/sh\n"
            + "while true\n"
            + "do\n"
            + f"  {shell_quote(script_path)}\n"
            + "  sleep 300\n"
            + "done\n"
            + "EOF\n"
            + f"chmod +x {shell_quote(loop_path)}\n"
            + "if command -v crontab >/dev/null 2>&1; then "
            + "(crontab -l 2>/dev/null | grep -v 'run_kaspi_cloud_agent.sh'; "
            + f"echo '*/5 * * * * {script_path}') | crontab -; "
            + "else "
            + f"if [ -f {shell_quote(pid_path)} ]; then kill $(cat {shell_quote(pid_path)}) 2>/dev/null || true; fi; "
            + f"nohup {shell_quote(loop_path)} >> {shell_quote(remote_dir)}/output/runner.log 2>&1 & "
            + f"echo $! > {shell_quote(pid_path)}; "
            + "fi"
        ]
    )


def build_nginx_config(port: int) -> str:
    return "\n".join(
        [
            "server {",
            "    listen 80 default_server;",
            "    listen [::]:80 default_server;",
            "    server_name _;",
            "",
            "    location / {",
            f"        proxy_pass http://127.0.0.1:{port};",
            "        proxy_http_version 1.1;",
            "        proxy_set_header Host $host;",
            "        proxy_set_header X-Real-IP $remote_addr;",
            "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
            "        proxy_set_header X-Forwarded-Proto $scheme;",
            "    }",
            "}",
        ]
    )


def build_systemd_service(remote_dir: str) -> str:
    return "\n".join(
        [
            "[Unit]",
            "Description=DOS Seller Kaspi cloud demping agent",
            "After=network-online.target",
            "Wants=network-online.target",
            "",
            "[Service]",
            "Type=simple",
            f"WorkingDirectory={remote_dir}",
            f"EnvironmentFile={remote_dir}/agent.env",
            f"ExecStart=/usr/bin/python3 {remote_dir}/kaspi_cloud_agent.py serve",
            "Restart=always",
            "RestartSec=5",
            "",
            "[Install]",
            "WantedBy=multi-user.target",
        ]
    )


def read_local_env() -> dict[str, str]:
    path = ROOT_DIR / ".env.local"
    result: dict[str, str] = {}
    if not path.exists():
        return result
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip()
    return result


def load_or_create_admin_token() -> str:
    if GCP_CONFIG_PATH.exists():
        try:
            payload = json.loads(GCP_CONFIG_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            payload = {}
        value = str(payload.get("adminToken") or "").strip()
        if value:
            return value
    import secrets

    return secrets.token_urlsafe(32)


def ssh_base(key_path: Path, user: str, host: str) -> list[str]:
    return [
        "ssh",
        "-i",
        str(key_path),
        "-o",
        "StrictHostKeyChecking=accept-new",
        f"{user}@{host}",
    ]


def scp_base(key_path: Path) -> list[str]:
    return ["scp", "-i", str(key_path), "-o", "StrictHostKeyChecking=accept-new"]


def shell_quote(value: str) -> str:
    return "'" + str(value).replace("'", "'\"'\"'") + "'"


def quote_env(value: str) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def run(command: list[str]) -> None:
    completed = subprocess.run(command, cwd=ROOT_DIR, text=True, capture_output=True)
    if completed.returncode != 0:
        raise GcpKaspiAgentDeployError(
            f"Command failed: {command[0]}\n{completed.stdout}\n{completed.stderr}"
        )
    if completed.stdout.strip():
        print(completed.stdout.strip())


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except GcpKaspiAgentDeployError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
