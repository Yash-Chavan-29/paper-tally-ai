"""Launch script for PaperTally AI."""

import socket
import uvicorn

from core.config import HOST, PORT


def _get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def main() -> None:
    lan_ip = _get_lan_ip()
    print("=" * 64)
    print("  PaperTally AI — Teacher Paper Counting & Verification Station")
    print("=" * 64)
    print(f"  Laptop Dashboard : http://127.0.0.1:{PORT}/")
    print(f"  LAN IP           : http://{lan_ip}:{PORT}/")
    print(f"  Mobile Scanner   : /mobile (requires HTTPS on phone via:")
    print(f"                     cloudflared tunnel --url http://localhost:{PORT} )")
    print("=" * 64)
    uvicorn.run("web.app:app", host=HOST, port=PORT, reload=False)


if __name__ == "__main__":
    main()
