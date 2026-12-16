"""Start or stop the native Ollama server used by StudyHub."""

import argparse
import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen

HOST = "127.0.0.1:11434"
LOG = Path("data/ollama.log")


def ready() -> bool:
    try:
        with urlopen(f"http://{HOST}/api/version", timeout=1) as response:
            return "version" in json.load(response)
    except (OSError, ValueError):
        return False


def start_server() -> None:
    if ready():
        print(f"Using running Ollama at {HOST}")
        return

    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("ab") as log:
        server = subprocess.Popen(
            ["ollama", "serve"],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if ready():
            print(f"Started Ollama at {HOST} (PID {server.pid}, log: {LOG})")
            return
        if server.poll() is not None:
            break
        time.sleep(0.5)
    raise SystemExit(f"Ollama failed to start. Check port 11434 and {LOG}.")


def server_pid() -> int | None:
    # Match the user's Ollama listener, excluding runners and Docker port forwards.
    result = subprocess.run(
        [
            "lsof",
            "-nP",
            "-t",
            "-a",
            "-u",
            str(os.getuid()),
            "-c",
            "/^ollama$/",
            f"-iTCP@{HOST}",
            "-sTCP:LISTEN",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode == 1 and not result.stderr:
        return None
    if result.returncode:
        raise SystemExit(f"Cannot identify Ollama: {result.stderr.strip()}")
    return int(result.stdout.strip())


def stop_server() -> None:
    pid = server_pid()
    if pid is None:
        print(f"No local Ollama listening at {HOST}.")
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if server_pid() is None:
            print(f"Stopped Ollama (PID {pid}).")
            return
        time.sleep(0.25)
    raise SystemExit(f"Ollama is still listening at {HOST}. Check for an auto-restarting service.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stop", action="store_true", help="Stop the local Ollama listener")
    if parser.parse_args().stop:
        stop_server()
        return

    if not shutil.which("ollama"):
        raise SystemExit("Install Ollama first (macOS: brew install ollama).")

    # Let Compose resolve .env and shell overrides exactly as it does for the workers.
    config = json.loads(
        subprocess.check_output(["docker", "compose", "config", "--format", "json"])
    )
    env = config["services"]["backend"]["environment"]
    models = [env["EMBEDDING_MODEL"]]
    if env["OPENAI_BASE_URL"].rstrip("/") == env["OLLAMA_URL"] + "/v1":
        models.append(env["MODEL_NAME"])
    elif env["OPENAI_BASE_URL"].startswith("http://ollama:"):
        raise SystemExit(
            "Update DOCKER_OPENAI_BASE_URL in .env to http://host.docker.internal:11434/v1"
        )

    os.environ["OLLAMA_HOST"] = HOST
    start_server()
    for model in models:
        if subprocess.run(["ollama", "show", model], capture_output=True).returncode:
            subprocess.run(["ollama", "pull", model], check=True)


if __name__ == "__main__":
    main()
