"""emberos-webctl: local administration of the web service (run with sudo).

sudo emberos-webctl pairing-code    show the setup code (also shown on the TV)
sudo emberos-webctl reset-password  forget the admin password; a new setup code appears on the TV
sudo emberos-webctl status          show whether setup is done and how many sessions exist
"""

from __future__ import annotations

import argparse
import grp
import os
import pwd
import sqlite3
import subprocess
import sys
import time

from ..paths import Paths

SERVICE = "emberos-web.service"


def _restart() -> None:
    subprocess.run(["systemctl", "restart", SERVICE], check=False)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="emberos-webctl", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("command", choices=["pairing-code", "reset-password", "status"])
    ns = ap.parse_args(argv)
    paths = Paths.from_env()
    if os.geteuid() != 0 and paths.root == Paths().root:
        print("emberos-webctl: run with sudo", file=sys.stderr)
        return 2

    if ns.command == "pairing-code":
        try:
            code = (paths.web_runtime_dir / "pairing-code").read_text().strip()
        except FileNotFoundError:
            print("no setup code: the admin password is already set (use reset-password to start over)")
            return 1
        print(f"setup code: {code}")
        return 0

    if ns.command == "reset-password":
        flag = paths.web_state_dir / "reset-admin"
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text(f"{time.time()}\n")
        try:  # the service user must be able to remove the flag
            os.chown(flag, pwd.getpwnam("emberos-web").pw_uid, grp.getgrnam("emberos-web").gr_gid)
        except (KeyError, PermissionError):
            pass
        _restart()
        print("admin password removed; all sessions logged out.")
        print("open the web page and enter the new setup code shown on the TV")
        print("(or run: sudo emberos-webctl pairing-code)")
        return 0

    # status: read-only, without creating files owned by root next to the database
    db = paths.web_db
    if not db.exists():
        print("web service has not run yet")
        return 1
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        admin = conn.execute("SELECT COUNT(*) FROM admin").fetchone()[0]
        sessions = conn.execute("SELECT COUNT(*) FROM sessions WHERE expires>?", (time.time(),)).fetchone()[0]
    finally:
        conn.close()
    print(f"admin password set: {'yes' if admin else 'no (setup mode)'}")
    print(f"active sessions:    {sessions}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
