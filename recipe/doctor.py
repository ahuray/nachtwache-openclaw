"""Check local prerequisites before make up. Never install or start anything."""
import ctypes
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / ".tools"
VERSION = "0.1.12"
PORTS = (8080, 8081, 9101, 9102, 9104, 9111, 9112, 9199, 9300, 19789)


def output(*args):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("OPENCLAW_", "OPENSHELL_")) and k != "PI_CODING_AGENT_DIR"}
    try:
        return subprocess.check_output(
            args, cwd="/tmp", env=env, stderr=subprocess.DEVNULL, text=True, timeout=10
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def check_docker():
    sock = Path("/var/run/docker.sock")
    endpoint = f"unix://{sock}"
    if not sock.is_socket() or not os.access(sock, os.R_OK | os.W_OK):
        return False, f"need a running Docker Engine and read/write access to {sock}"
    context = output("docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if context != endpoint or os.getenv("DOCKER_HOST", endpoint) != endpoint:
        return False, f"select a local Docker context using {endpoint}"
    version = output("docker", "--host", endpoint, "version", "--format", "{{.Server.Version}}")
    if not version or not re.match(r"^\d+\.", version) or int(version.split(".")[0]) < 28:
        return False, "need a reachable local Docker Engine 28+ (check docker version)"
    return True, f"local Docker Engine {version}, socket accessible"


def port_free(port):
    with socket.socket() as test:
        test.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            test.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def checks():
    arch = platform.machine()
    supported = sys.platform == "linux" and arch in ("x86_64", "aarch64")
    yield supported, f"Linux x86_64 or aarch64 required (found {sys.platform} {arch})"
    if supported:
        # landlock_create_ruleset(NULL, 0, LANDLOCK_CREATE_RULESET_VERSION)
        # is syscall 444 on both supported architectures. Query only.
        abi = ctypes.CDLL(None).syscall(444, None, ctypes.c_size_t(0), 1)
        yield abi > 0, f"Landlock ABI {abi}" if abi > 0 else "need an enabled Landlock LSM"
        yield Path("/proc/sys/kernel/seccomp/actions_avail").is_file(), "kernel seccomp filters"
    yield sys.version_info >= (3, 10), f"Python 3.10+ (found {platform.python_version()})"
    commands = [
        "bash", "docker", "node", "openclaw", "ssh", "jq", "ss", "curl",
        "tar", "sha256sum", "make", "flock", "awk", "grep", "nohup", "base64", "timeout", "setsid", "env",
    ]
    missing = [name for name in commands if not shutil.which(name)]
    yield not missing, "missing commands: " + " ".join(missing) if missing else "required commands on PATH"
    yield output("env", "--default-signal=TERM", "bash", "-c", "echo ok") == "ok", (
        "env supports --default-signal=TERM"
    )
    yield check_docker()
    node = output("node", "--version")
    match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", node)
    version = tuple(map(int, match.groups())) if match else ()
    yield (24, 22, 1) <= version < (25,) or version >= (26, 12, 1), (
        f"Node 24.22.1+ (24.x) or 26.12.1+ (found {node or 'unavailable'})"
    )
    profile = Path.home() / ".openclaw-nightshift"
    if profile.is_symlink() or (profile / "openclaw.json").is_symlink():
        yield False, "refusing a symlinked nightshift profile or config"
    else:
        claw = output("openclaw", "--profile", "nightshift", "--version")
        yield claw.split()[:2] == ["OpenClaw", "2026.12.14"], "OpenClaw 2026.12.14 (nightshift)"
    for name in ("openshell", "openshell-prover"):
        binary = TOOLS / f"{name}-v{VERSION}" / name
        if binary.exists():
            yield output(binary, "--version") == f"{name} {VERSION}", f"{name} {VERSION} in .tools"
        else:
            yield True, f"{name} {VERSION} will be downloaded by make up"
    busy = [str(port) for port in PORTS if not port_free(port)]
    if busy:
        yield False, f"127.0.0.1 ports unavailable: {', '.join(busy)} (check ss -ltn)"
    else:
        yield True, "127.0.0.1 ports free: " + ", ".join(map(str, PORTS))


if __name__ == "__main__":
    failed = False
    for ok, message in checks():
        print("PASS" if ok else "FAIL", message)
        failed |= not ok
    print("INFO 127.0.0.1:8787 (planned approval page)", "free" if port_free(8787) else "unavailable")
    sys.exit(int(failed))
