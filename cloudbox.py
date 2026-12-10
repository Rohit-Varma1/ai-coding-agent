"""The cloud box seen from the Mac's ai (Rohit, 2026-11-13: ai cloud, the same ai on an AWS box for when the Mac is off).
The page's ☁️ chip shows whether the box is on and what this session has cost, and starts or stops it. It asks AWS
through the `aws` command with the profile in the "cloud" setting; a machine without that setting (the box itself)
shows no chip.

Setting "cloud": {"instance": "i-…", "region": "us-east-2", "profile": "ai-remote", "page": "https://…:8443/"}."""
from __future__ import annotations

import datetime
import json
import shutil
import subprocess
import threading
import time

RATES = {"c7i.2xlarge": 0.357, "m7i.xlarge": 0.2016, "m7i-flex.large": 0.0958, "c7i.4xlarge": 0.714}  # USD/hour
_CACHE = {"at": 0.0, "value": None}
_LOCK = threading.Lock()


def settings(config: dict) -> dict | None:
    c = config.get("cloud")
    return c if isinstance(c, dict) and c.get("instance") and c.get("profile") else None


def _aws() -> str | None:
    return shutil.which("aws") or next((p for p in ("/opt/homebrew/bin/aws", "/usr/local/bin/aws")
                                        if shutil.which(p)), None)


def _run(c: dict, *args: str, timeout: float = 20) -> dict:
    exe = _aws()
    if not exe:
        raise RuntimeError("the aws command isn't installed")
    r = subprocess.run([exe, "--profile", c["profile"], "--region", c.get("region") or "us-east-2", "--output", "json",
                        *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1][:200] if (r.stderr or r.stdout).strip()
                           else f"aws exited {r.returncode}")
    return json.loads(r.stdout or "{}")


def status(config: dict, fresh: bool = False) -> dict:
    """{"on": False} without the setting; else the box's state, type, hourly rate, time on and this session's cost."""
    c = settings(config)
    if not c:
        return {"on": False}
    with _LOCK:
        if not fresh and _CACHE["value"] and time.time() - _CACHE["at"] < 15:
            return _CACHE["value"]
        try:
            i = _run(c, "ec2", "describe-instances", "--instance-ids", c["instance"])["Reservations"][0]["Instances"][0]
            state, kind = i["State"]["Name"], i["InstanceType"]
            rate = RATES.get(kind)
            up = None
            if state == "running":
                started = datetime.datetime.fromisoformat(i["LaunchTime"].replace("Z", "+00:00")).timestamp()
                up = max(0, int(time.time() - started))
            value = {"on": True, "state": state, "type": kind, "rate": rate, "up_seconds": up,
                     "session_cost": round(up / 3600 * rate, 2) if up and rate else 0.0,
                     "page": c.get("page") or "", "at": int(time.time())}
        except Exception as exc:  # no network, signed out, AWS slow: said on the chip, never an error page
            value = {"on": True, "state": "unknown", "error": str(exc)[:200], "page": c.get("page") or "",
                     "at": int(time.time())}
        _CACHE.update(at=time.time(), value=value)
        return value


def act(config: dict, action: str) -> dict:
    """Start or stop the box; then its fresh state."""
    c = settings(config)
    if not c:
        return {"on": False}
    if action not in ("start", "stop"):
        raise ValueError("start or stop")
    _run(c, "ec2", f"{action}-instances", "--instance-ids", c["instance"])
    return status(config, fresh=True)


def _money(x: float) -> str:
    return f"${x:.2f}"


def ping_message(args: list[str]) -> dict:
    """The push cloud/ai-cloud-ping sends about the box itself, from its arguments (see that script). "_link": True
    when tapping it should open ai cloud. 2026-11-17: he asked to be told whenever the box keeps running; the 2-hourly
    "still on" push says how long, what keeps it on, and the month's hours and cost so far (box hours only: the disk
    adds about 10 cents a day, on or off)."""
    what = args[0] if args else "started"

    def num(i: int, default: float) -> float:
        try:
            return float(args[i])
        except (IndexError, ValueError):
            return default

    def month(i: int) -> str:
        mins, price = num(i, -1), num(i + 1, 0.36)
        if mins < 0:
            return ""
        return f" This month: {mins / 60:.1f} h on, about {_money(mins / 60 * price)}."

    if what == "still":
        hours = int(num(1, 2))
        why = args[2] if len(args) > 2 and args[2] else "nothing"
        return {"title": f"ai cloud still on ({hours} h)",
                "message": f"The cloud box has been on {hours} hours. Keeping it on: {why}.{month(3)} "
                           "Tap to open ai cloud.", "tags": ["cloud"], "priority": 3, "_link": True}
    if what == "idle":
        mins = int(num(1, 30))
        return {"title": "ai cloud switched off",
                "message": f"Nothing happened on the cloud box for {mins} minutes, so it switched itself off.{month(2)} "
                           "Start it again from the one-tap page.", "tags": ["cloud"], "priority": 2}
    return {"title": "ai cloud started", "message": "The cloud box is on ($0.36 an hour). Tap to open ai cloud. "
            "It switches itself off after 30 idle minutes, and tells you every 2 hours it stays on.",
            "tags": ["cloud"], "priority": 3, "_link": True}


BOX_SCRIPTS = ("ai-idle-stop", "ai-cloud-ping", "ai-sync")  # cloud/<name> -> /usr/local/bin/<name> on the box
HOURS_BEFORE_COUNTING = {"2026-11": 95040}  # seconds the box ran in November 2026 before ai-idle-stop counted them
# (AWS: $9.44 of EC2 by Nov 16 at $0.357 an hour, about 26.4 hours)


def install_box_scripts(repo, bin_dir="/usr/local/bin", state="/var/lib/ai-idle", sudo=("sudo", "-n")) -> list[str]:
    """On ai cloud only (its idle script is installed): put the repo's newer box scripts in place, as ai starts at boot
    after ai-sync pulled them from GitHub. 2026-11-17: the box was off when the idle fix was made, and its scripts are
    copies outside the repo, so a fix never reached it by itself. Returns what it installed; never raises."""
    from pathlib import Path
    done = []
    try:
        repo, bin_dir = Path(repo), Path(bin_dir)
        if not (bin_dir / "ai-idle-stop").is_file():
            return done  # not the box (the Mac, or a box set up differently)
        for name in BOX_SCRIPTS:
            src, dst = repo / "cloud" / name, bin_dir / name
            if src.is_file() and (not dst.is_file() or dst.read_bytes() != src.read_bytes()):
                r = subprocess.run([*sudo, "install", "-m", "755", str(src), str(dst)], capture_output=True, timeout=20)
                if r.returncode == 0:
                    done.append(name)
        month = datetime.date.today().strftime("%Y-%m")
        seed = HOURS_BEFORE_COUNTING.get(month)
        if seed and not (Path(state) / f"month-{month}").exists():
            subprocess.run([*sudo, "sh", "-c", f'mkdir -p "{state}" && [ ! -e "{state}/month-{month}" ] && '
                            f'echo {seed} > "{state}/month-{month}"'], capture_output=True, timeout=20)
    except Exception:
        pass
    return done
