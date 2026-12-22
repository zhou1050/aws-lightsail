"""Read allowlisted program metadata without retrieving configuration contents."""
import asyncio
import json
import re
import shlex
from pathlib import PurePosixPath

from app.services.server_ops import UNIT, read

TOKEN = re.compile(r"^[A-Za-z0-9_.@/-]{1,180}$")
IMAGE = re.compile(r"^(v2node|v2bx):([vV]?\d[\w.-]{0,48})$", re.I)


def token(value):
    return value if TOKEN.fullmatch(value) else None


def configuration_path(value):
    path = PurePosixPath(value)
    return value if token(value) and path.is_absolute() and ".." not in path.parts else None


async def scan(conn):
    async def query(command):
        try:
            code, output = await read(conn, command)
            return output if code == 0 else None
        except TimeoutError:
            return None

    system, arch, release, units, containers = await asyncio.gather(
        query("uname -s"), query("uname -m"),
        query("awk -F= '/^(ID|VERSION_ID)=/{print}' /etc/os-release"),
        query("LC_ALL=C systemctl list-units --all --type=service --plain --no-legend 'v2node*' 'v2bx*' 'V2bX*' 'V2BX*'"),
        query("""docker ps -a --format '{"Names":{{json .Names}},"Image":{{json .Image}},"State":{{json .State}}}'"""),
    )
    os_info = {}
    for line in (release or "").splitlines():
        key, _, value = line.partition("=")
        if key in {"ID", "VERSION_ID"}:
            os_info[key] = token(value.strip('"'))
    names = sorted({line.split()[0] for line in (units or "").splitlines()
                    if line.split() and UNIT.fullmatch(line.split()[0])})
    slots = asyncio.Semaphore(4)

    async def scan_unit(name):
        async with slots:
            data = await query("LC_ALL=C systemctl show -p ActiveState -p NRestarts -p FragmentPath -- " + shlex.quote(name))
        fields = dict(line.split("=", 1) for line in (data or "").splitlines() if "=" in line)
        return dict(runtime="systemd", name=name, program="v2node" if name.lower().startswith("v2node") else "V2bX",
                    status=token(fields.get("ActiveState", "")), version=None,
                    restarts=int(fields["NRestarts"]) if re.fullmatch(r"[0-9]{1,9}", fields.get("NRestarts", "")) else None,
                    unit_path=configuration_path(fields.get("FragmentPath", "")), log_source="journal")

    services = list(await asyncio.gather(*(scan_unit(name) for name in names[:16])))
    docker_rows = []
    for line in (containers or "").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        name, image, state = (item.get(key) for key in ("Names", "Image", "State"))
        if not isinstance(name, str) or not token(name) or not isinstance(image, str):
            continue
        image_name = PurePosixPath(image.split("@", 1)[0]).name
        match = IMAGE.fullmatch(image_name)
        program = image_name.partition(":")[0].lower()
        if program not in {"v2node", "v2bx"}:
            continue
        docker_rows.append(dict(runtime="docker", name=name, program="V2bX" if program == "v2bx" else program,
                                status=token(state) if isinstance(state, str) else None,
                                version=match[2] if match else None, version_source="image_tag" if match else None,
                                restarts=None, log_source="docker"))
    services.extend(sorted(docker_rows, key=lambda row: row["name"])[:32])
    paths = await query("for p in /etc/v2node/config.json /etc/V2bX/config.json /etc/v2bx/config.json; do if test -f \"$p\"; then printf '%s\\n' \"$p\"; fi; done")
    known_paths = set((paths or "").splitlines())
    for service in services:
        service["compatibility"] = "identified" if service.get("version") else "pending"
        possible = ("/etc/v2node/config.json",) if service["program"] == "v2node" else (
            "/etc/V2bX/config.json", "/etc/v2bx/config.json")
        service["config_candidates"] = [path for path in possible if path in known_paths] if service["runtime"] == "systemd" else []
    return dict(system=token(system or ""), architecture=token(arch or ""), os=os_info,
                systemd="ok" if units is not None else "unavailable",
                docker="ok" if containers is not None else "unavailable", services=services)
