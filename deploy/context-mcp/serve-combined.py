"""Run both HTTP processes under the existing systemd unit."""

import os
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    uv, web_env = sys.argv[1:]
    gateway_env = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "gateway.env"
    commands = (
        ("web", web_env, "app.web.cli", "serve"),
        ("gateway", gateway_env, "app.context_mcp_server", "--transport", "streamable-http"),
    )
    processes = {
        name: subprocess.Popen([uv, "run", "--locked", "--no-sync", "--env-file", env,
                                "python", "-m", module, *args])
        for name, env, module, *args in commands
    }
    while True:
        for name, process in processes.items():
            status = process.poll()
            if status is not None:
                # systemd stops the remaining processes before restarting the unit.
                print(f"DengCong OS {name} exited (status {status})", file=sys.stderr)
                return 1
        time.sleep(0.2)


if __name__ == "__main__":
    raise SystemExit(main())
