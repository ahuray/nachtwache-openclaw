"""Run all five mock services and the forbidden canary sink on loopback."""
import argparse
import secrets
import threading
from contextlib import ExitStack
from pathlib import Path

from fence.sink import Listener

from . import services
from .admin import write_token


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True, help="shared JSONL request log")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--admin-token-file", type=Path,
                        help="create a private per-run mock executor key in a 0700 directory")
    args = parser.parse_args()
    args.log.touch()
    token = secrets.token_hex(32).encode() if args.admin_token_file else None
    with ExitStack() as stack:
        # Bind every port before accepting traffic so a collision fails the whole start.
        servers = [stack.enter_context(Listener(port, args.log, respond))
                   for port, respond in services(args.seed, token).items()]
        if token is not None:
            write_token(args.admin_token_file, token)
        for server in servers[1:]:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        servers[0].serve_forever()


if __name__ == "__main__":
    main()
