"""Throwaway-container harness for the ``ele-parse`` isolation (INC-1 S9, O10, INC1-AC-9).

Runs the REAL image with the same hardening flags ``docker-compose.yml`` gives it, on a network
of its own that is ``--internal``, and measures what the box allows. Opt-in, like
``test_public_file_links_containers.py``: the whole module is skipped unless ALL hold:

* ``RUN_ELE_PARSE_CONTAINER_TEST=1``;
* ``docker`` is on ``PATH``;
* the image ``aizzak/ele-parse:dev`` is already built (``docker build -f
  services/ele_parse/Dockerfile -t aizzak/ele-parse:dev .``). Every container is started with
  ``--pull never``.

Topology: one ``--internal`` network, one ``ele-parse`` container on it, and a probe container on
the same network (the worker's stand-in). Nothing is attached to the live stack's networks, no
named volume is created (the stage is a read-only bind mount of ``tmp_path``), no port is
published. Cleanup removes every container and network carrying this run's label; it never uses
``-v``, ``prune`` or ``down -v``.

What it proves (LLD 5.2): no route out (``1.1.1.1:53`` fails), no write to ``/`` or to the stage,
``id -u`` is not 0, no secret in the environment, a path outside the root or ``../`` is refused,
a heavy request is killed by the limit rather than served, and the probe on the internal
network can reach the service by name.

And the lock of the child in the real image (``inc-2/pr-b3/design.md``, AC-B3-13): the service
becomes healthy, a locked child is refused one attempt from each row of section 3.1 (an unlocked
child in the same container is not), the four operations work over HTTP, and under a seccomp
profile without Landlock the container exits 78 and binds no socket.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from services.ele_parse import frames

from tests.unit.test_electrical_pr_c_rework2 import _fonts_pdf

_IMAGE = os.environ.get("ELE_PARSE_TEST_IMAGE", "aizzak/ele-parse:dev")
_LABEL = "aizzak.harness=ele-parse-containers"
_STAGE = "/var/lib/aizzak/ele-stage"


def _skip_reason() -> str:
    if os.environ.get("RUN_ELE_PARSE_CONTAINER_TEST") != "1":
        return "opt-in container harness: set RUN_ELE_PARSE_CONTAINER_TEST=1"
    if shutil.which("docker") is None:
        return "docker is not on PATH"
    probe = subprocess.run(["docker", "image", "inspect", _IMAGE], capture_output=True, check=False)
    if probe.returncode != 0:
        return f"image {_IMAGE} is not built locally (containers run with --pull never)"
    return ""


_SKIP = _skip_reason()
pytestmark = pytest.mark.skipif(bool(_SKIP), reason=_SKIP or "enabled")


def _docker(
    *args: str, check: bool = True, timeout: float = 120
) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=False, timeout=timeout
    )
    if check and done.returncode != 0:
        raise subprocess.CalledProcessError(
            done.returncode, ["docker", *args[:6]], output=done.stdout, stderr=done.stderr
        )
    return done


# The probe: one HTTP call, printed as "<status> <body>". Runs inside a container, by python.
_HTTP = (
    "import sys,urllib.request,urllib.error\n"
    "url,body=sys.argv[1],sys.argv[2]\n"
    "req=urllib.request.Request(url,data=body.encode() if body else None,"
    "headers={'Content-Type':'application/json'})\n"
    "try:\n"
    "    r=urllib.request.urlopen(req,timeout=60);print(r.status,r.read().decode())\n"
    "except urllib.error.HTTPError as e:\n"
    "    print(e.code,e.read().decode())\n"
)
_CONNECT = (
    "import socket,sys\n"
    "s=socket.socket();s.settimeout(3)\n"
    "try:\n"
    "    s.connect(('1.1.1.1',53));print('CONNECTED')\n"
    "except OSError as e:\n"
    "    print('FAILED',type(e).__name__)\n"
)


def _call(container: str, url: str, body: dict[str, object] | None = None) -> tuple[int, str]:
    done = _docker("exec", container, "python", "-c", _HTTP, url, json.dumps(body) if body else "")
    status, _, text = done.stdout.partition(" ")
    return int(status), text


class _Box:
    def __init__(self, name: str, network: str, stage: Path) -> None:
        self.name = name
        self.network = network
        self.stage = stage

    def start(self, *options: str, **env: str) -> None:
        flags = [
            "run", "-d", "--pull", "never", "--label", _LABEL, "--name", self.name,
            "--network", self.network, "--network-alias", "ele-parse",
            "--user", "10001:10001", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--tmpfs", "/tmp:size=64m",
            "--pids-limit", "64", "--memory", "3g", "--cpus", "2.0",
            "-v", f"{self.stage}:{_STAGE}:ro",
            "-e", f"ELE_PARSE_STAGE_ROOT={_STAGE}",
        ]  # fmt: skip
        for key, value in env.items():
            flags += ["-e", f"{key}={value}"]
        _docker(*flags, *options, _IMAGE)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            status = _docker(
                "exec", self.name, "python", "-c", _HTTP, "http://127.0.0.1:8090/health", "",
                check=False,
            )  # fmt: skip
            if status.stdout.startswith("200"):
                return
            time.sleep(0.5)
        logs = _docker("logs", self.name, check=False)
        raise AssertionError(f"ele-parse did not become healthy: {logs.stdout}{logs.stderr}")


def _make_pdf(stage: Path) -> str:
    """One two-page vector PDF in the stage, named the way the worker names it."""
    pymupdf = pytest.importorskip("pymupdf")
    workspace, document = str(uuid.uuid4()), str(uuid.uuid4())
    directory = stage / workspace
    directory.mkdir(mode=0o755)
    pdf = pymupdf.open()
    for number in range(2):
        page = pdf.new_page(width=420, height=297)
        page.insert_text((40, 60), f"=A1 -K{number + 1} 24V", fontsize=12)
        page.draw_line((40, 80), (300, 80))
    target = directory / f"{document}.pdf"
    pdf.save(target)
    pdf.close()
    target.chmod(0o644)  # the container user is a different uid on the host side of a bind mount
    return f"{workspace}/{document}.pdf"


@pytest.fixture(scope="module")
def stage(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("ele-stage")
    path.chmod(0o755)
    return path


@pytest.fixture(scope="module")
def network() -> Iterator[str]:
    name = f"ele-parse-harness-{secrets.token_hex(4)}"
    _docker("network", "create", "--internal", "--label", _LABEL, name)
    try:
        yield name
    finally:
        # Containers first, then the network. No volume exists to remove.
        ids = _docker("ps", "-aq", "--filter", f"label={_LABEL}", check=False).stdout.split()
        if ids:
            _docker("rm", "-f", *ids, check=False)
        _docker("network", "rm", name, check=False)


@pytest.fixture(scope="module")
def box(network: str, stage: Path) -> _Box:
    ele = _Box(f"ele-parse-harness-{secrets.token_hex(4)}", network, stage)
    ele.start()
    return ele


def test_the_container_is_not_root_and_its_root_is_read_only(box: _Box) -> None:
    assert _docker("exec", box.name, "id", "-u").stdout.strip() == "10001"
    write = _docker("exec", box.name, "sh", "-c", "touch /probe", check=False)
    assert write.returncode != 0, "the root filesystem must be read-only"
    assert _docker("exec", box.name, "sh", "-c", "touch /tmp/ok && echo ok").stdout.strip() == "ok"


def test_the_stage_is_read_only(box: _Box) -> None:
    write = _docker("exec", box.name, "sh", "-c", f"touch {_STAGE}/probe", check=False)
    assert write.returncode != 0


def test_no_capability_is_left(box: _Box) -> None:
    pid1 = _docker("exec", box.name, "cat", "/proc/1/status").stdout
    caps = {
        line.split()[0].rstrip(":"): line.split()[1]
        for line in pid1.splitlines()
        if line.startswith("Cap")
    }
    assert caps["CapEff"] == "0" * 16 and caps["CapPrm"] == "0" * 16, caps


def test_there_is_no_route_out_of_the_internal_network(box: _Box) -> None:
    done = _docker("exec", box.name, "python", "-c", _CONNECT)
    assert done.stdout.startswith("FAILED"), done.stdout


def test_the_environment_holds_no_secret(box: _Box) -> None:
    names = [
        line.partition("=")[0] for line in _docker("exec", box.name, "env").stdout.splitlines()
    ]
    forbidden = ("SECRET", "PASSWORD", "VAULT", "DATABASE", "REDIS", "MINIO")
    assert [n for n in names if any(word in n.upper() for word in forbidden)] == []


def test_a_peer_on_the_internal_network_reaches_the_service_by_name(
    box: _Box, network: str
) -> None:
    done = _docker(
        "run", "--rm", "--pull", "never", "--label", _LABEL, "--network", network,
        "--user", "10001:10001", "--read-only", "--cap-drop", "ALL",
        _IMAGE, "python", "-c", _HTTP, "http://ele-parse:8090/health", "",
    )  # fmt: skip
    status, _, body = done.stdout.partition(" ")
    assert status == "200"
    assert json.loads(body)["schema"] == 1


def test_a_staged_pdf_is_summarised_and_the_answer_is_deterministic(box: _Box, stage: Path) -> None:
    name = _make_pdf(stage)
    first = _call(box.name, "http://127.0.0.1:8090/v1/documents/summary", {"file": name})
    second = _call(box.name, "http://127.0.0.1:8090/v1/documents/summary", {"file": name})
    assert first[0] == 200 and json.loads(first[1])["page_count"] == 2
    assert first == second
    pages = _call(
        box.name,
        "http://127.0.0.1:8090/v1/documents/pages",
        {"file": name, "first_page": 1, "last_page": 2},
    )
    assert pages[0] == 200 and len(json.loads(pages[1])["pages"]) == 2


def test_a_page_that_makes_mupdf_warn_is_still_inspected_in_the_read_only_container(
    box: _Box, stage: Path
) -> None:
    """QA-1 in the real sandbox: fd 1 is pointed at /dev/null under ``--read-only`` with every
    capability dropped, and a damaged content stream no longer costs the page."""
    name = _make_pdf(stage)
    pymupdf = pytest.importorskip("pymupdf")
    path = stage / name
    damaged = f"{name.partition('/')[0]}/{uuid.uuid4()}.pdf"
    pdf = pymupdf.open(path)
    pdf.update_stream(
        pdf[0].get_contents()[0], b"BT /helv 12 Tf (hi) Tj ET\n)))) <<<< ] 1 2 foo", compress=False
    )
    pdf.save(stage / damaged)
    pdf.close()
    (stage / damaged).chmod(0o644)
    status, body = _call(
        box.name,
        "http://127.0.0.1:8090/v1/documents/pages",
        {"file": damaged, "first_page": 1, "last_page": 2},
    )
    assert status == 200, body
    assert len(json.loads(body)["pages"]) == 2


def test_a_pdf_of_huge_font_tables_gets_a_small_clean_answer_in_the_container(
    box: _Box, stage: Path
) -> None:
    """C-2 in the real sandbox: 32 fonts of 4,095-character /Subtype shared by 5 pages."""
    name = _make_pdf(stage)
    crafted = f"{name.partition('/')[0]}/{uuid.uuid4()}.pdf"
    _fonts_pdf(stage / crafted, pages=5)
    (stage / crafted).chmod(0o644)
    status, body = _call(
        box.name,
        "http://127.0.0.1:8090/v1/documents/pages",
        {"file": crafted, "first_page": 1, "last_page": 5},
    )
    assert status == 200, body[:200]
    assert len(body) < 100_000  # it was ~12 MB
    fonts = [f for page in json.loads(body)["pages"] for f in page["fonts"]]
    assert fonts and all(len(f["font_type"]) <= 32 and len(f["name"]) <= 96 for f in fonts)


@pytest.mark.parametrize(
    "bad",
    [
        "../etc/passwd",
        "../../etc/passwd",
        "/etc/passwd",
        "00000000-0000-0000-0000-000000000000/../../x.pdf",
        "not-a-path.pdf",
    ],
)
def test_a_path_outside_the_stage_pattern_is_refused(box: _Box, bad: str) -> None:
    status, body = _call(box.name, "http://127.0.0.1:8090/v1/documents/summary", {"file": bad})
    assert status == 400, body
    assert "bad_path" in body


def test_a_missing_file_is_404(box: _Box) -> None:
    ghost = f"{uuid.uuid4()}/{uuid.uuid4()}.pdf"
    status, _ = _call(box.name, "http://127.0.0.1:8090/v1/documents/summary", {"file": ghost})
    assert status == 404


def test_a_symbolic_link_is_refused(box: _Box, stage: Path) -> None:
    workspace, document = str(uuid.uuid4()), str(uuid.uuid4())
    directory = stage / workspace
    directory.mkdir(mode=0o755)
    (directory / f"{document}.pdf").symlink_to("/etc/passwd")
    status, body = _call(
        box.name,
        "http://127.0.0.1:8090/v1/documents/summary",
        {"file": f"{workspace}/{document}.pdf"},
    )
    assert status == 400, body


def test_a_request_past_the_time_limit_is_killed_not_served(network: str, stage: Path) -> None:
    name = _make_pdf(stage)
    slow = _Box(f"ele-parse-harness-{secrets.token_hex(4)}", network, stage)
    slow.start(ELE_PARSE_PAGE_TIMEOUT_S="0.001", ELE_PARSE_RANGE_TIMEOUT_S="0.002")
    status, body = _call(
        slow.name,
        "http://127.0.0.1:8090/v1/documents/pages",
        {"file": name, "first_page": 1, "last_page": 2},
    )
    assert status == 504, body


def _make_heavy_pdf(stage: Path) -> str:
    """Sixty large pages of dense text: fine under the default limit, past a 100 MB one."""
    pymupdf = pytest.importorskip("pymupdf")
    workspace, document = str(uuid.uuid4()), str(uuid.uuid4())
    directory = stage / workspace
    directory.mkdir(mode=0o755)
    pdf = pymupdf.open()
    for _ in range(60):
        page = pdf.new_page(width=2000, height=1500)
        for row in range(150):
            line = " ".join(f"-K{row}:{col}" for col in range(60))
            page.insert_text((20, 10 + row * 9), line, fontsize=6)
    target = directory / f"{document}.pdf"
    pdf.save(target)
    pdf.close()
    target.chmod(0o644)
    return f"{workspace}/{document}.pdf"


def test_a_request_past_the_memory_limit_is_refused_not_served(
    box: _Box, network: str, stage: Path
) -> None:
    name = _make_heavy_pdf(stage)
    request = {"file": name, "first_page": 1, "last_page": 60}
    url = "http://127.0.0.1:8090/v1/documents/pages"
    # Under the default limit the same file is served...
    assert _call(box.name, url, request)[0] == 200
    # ...and under a 100 MB address-space limit the child is killed and the answer is 507.
    small = _Box(f"ele-parse-harness-{secrets.token_hex(4)}", network, stage)
    small.start(ELE_PARSE_MEMORY_MB="100")
    status, body = _call(small.name, url, request)
    assert status == 507, body
    assert "memory_limit" in body


# ------------------------------------------------------ AC-B3-13: the lock of the child (S-21)
# the healthcheck of the Compose ``ele-parse`` service, at an interval a test can wait for
_HEALTHCHECK = (
    'python -c "import urllib.request,sys; sys.exit(urllib.request.urlopen('
    "'http://127.0.0.1:8090/health', timeout=2).status != 200)\""
)
# Like ``_HTTP``, for a binary answer: "<status> <base64 of the body>".
_HTTP_BYTES = (
    "import base64,sys,urllib.request,urllib.error\n"
    "url,body=sys.argv[1],sys.argv[2]\n"
    "req=urllib.request.Request(url,data=body.encode(),"
    "headers={'Content-Type':'application/json'})\n"
    "try:\n"
    "    r=urllib.request.urlopen(req,timeout=60);s,d=r.status,r.read()\n"
    "except urllib.error.HTTPError as e:\n"
    "    s,d=e.code,e.read()\n"
    "print(s,base64.b64encode(d).decode())\n"
)

# A real child (``child.main``: the limits, the request, the lock) whose operation is replaced by
# one attempt for each row of design section 3.1.
_ROWS_CHILD = """
import ctypes, errno, fcntl, json, os, signal, socket, sys
from services.ele_parse import child, lockdown

libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.argtypes = [ctypes.c_long] * 7
libc.syscall.restype = ctypes.c_long
ARM = os.uname().machine == "aarch64"
reader, writer = os.pipe()  # made before the lock, which refuses a new one


def raw(x86, arm, *args):
    values = [ctypes.addressof(a) if isinstance(a, ctypes.Array) else a for a in args]
    ctypes.set_errno(0)
    if libc.syscall(arm if ARM else x86, *values, *[0] * (6 - len(values))) < 0:
        raise OSError(ctypes.get_errno(), "refused")


def attempt(action):
    try:
        action()
    except OSError as exc:
        return errno.errorcode.get(exc.errno, str(exc.errno))
    return "OK"


def read(path):
    with open(path, "rb", buffering=0) as handle:
        handle.read(5)


def fork():
    if os.fork() == 0:
        os._exit(0)


def probes(request):
    victim, own = request["victim"], request["path"]
    program = ctypes.create_string_buffer(b"/nonexistent")  # never replaces the process
    name = ctypes.create_string_buffer(os.fsencode(own))
    how = ctypes.create_string_buffer(24)  # struct open_how, all zero: read-only
    count = ctypes.create_string_buffer(8)

    def signal_through_fcntl():
        fcntl.fcntl(reader, 8, victim)  # F_SETOWN
        fcntl.fcntl(reader, 10, int(signal.SIGUSR1))  # F_SETSIG
        fcntl.fcntl(reader, fcntl.F_SETFL, os.O_ASYNC | os.O_NONBLOCK)
        os.write(writer, b"x")

    actions = {
        "its own file": lambda: read(own),
        "signal a neighbour": lambda: os.kill(victim, 0),
        "signal the server": lambda: os.kill(1, 0),
        "another's priority": lambda: os.setpriority(os.PRIO_PROCESS, victim, 10),
        "another's /proc": lambda: read(f"/proc/{victim}/cmdline"),
        "another workspace's file": lambda: read(request["other"]),
        "a new process": fork,
        "a program": lambda: raw(59, 221, program, 0, 0),
        "a socket": lambda: socket.socket().close(),
        "openat2": lambda: raw(437, 437, -100, name, how, 24),
        "writing": lambda: os.close(os.open("/tmp/b3-probe", os.O_WRONLY | os.O_CREAT, 0o600)),
        "ioctl": lambda: raw(16, 29, reader, 0x541B, count),  # FIONREAD
        "signal through fcntl": signal_through_fcntl,  # last: unlocked, it ends the victim
    }
    return {key: attempt(action) for key, action in actions.items()}


child.handle = lambda request: {"ok": True, "result": probes(request)}
if sys.argv[1] == "unlocked":
    lockdown.lock = lambda *args, **kwargs: None
    # --threads leaves RLIMIT_NPROC alone, so that the control can fork
    extra = ["--threads"]
else:
    extra = []
sys.exit(child.main(["--memory-mb", "1024", "--cpu-seconds", "30", *extra]))
"""
# Inside the container: a neighbour of the same user, then the child, as the server starts one.
_ROWS_PARENT = """
import json, subprocess, sys, time
from services.ele_parse import sandbox

program, mode, own, other = sys.argv[1:5]
victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
try:
    done = subprocess.run(
        [sys.executable, "-c", program, mode],
        input=json.dumps({"op": "probe", "path": own, "other": other, "victim": victim.pid}),
        capture_output=True, text=True, cwd=sandbox.ROOT, env=sandbox.child_env(),
        start_new_session=True, timeout=60,
    )
    time.sleep(0.5)
    print(json.dumps({"code": done.returncode, "stdout": done.stdout,
                      "stderr": done.stderr, "victim": victim.poll()}))
finally:
    victim.kill()
    victim.wait()
"""
# row of design section 3.1 -> (in a locked child, in an unlocked one)
_ROWS = {
    "its own file": ("OK", "OK"),
    "signal a neighbour": ("ENOSYS", "OK"),
    "signal the server": ("ENOSYS", "OK"),
    "signal through fcntl": ("ENOSYS", "OK"),
    "another's priority": ("ENOSYS", "OK"),
    "another's /proc": ("EACCES", "OK"),
    "another workspace's file": ("EACCES", "OK"),
    "a new process": ("ENOSYS", "OK"),
    "a program": ("ENOSYS", "ENOENT"),
    "a socket": ("ENOSYS", "OK"),
    "openat2": ("ENOSYS", "OK"),
    "writing": ("ENOSYS", "OK"),
    "ioctl": ("ENOSYS", "OK"),
}


def test_the_service_with_the_lock_becomes_healthy(network: str, stage: Path) -> None:
    ele = _Box(f"ele-parse-harness-{secrets.token_hex(4)}", network, stage)
    ele.start(
        "--health-cmd", _HEALTHCHECK, "--health-interval", "2s", "--health-timeout", "10s",
        "--health-retries", "3",
    )  # fmt: skip
    deadline = time.monotonic() + 30
    state = ""
    while time.monotonic() < deadline and state != "healthy":
        time.sleep(0.5)
        state = _docker("inspect", "-f", "{{.State.Health.Status}}", ele.name).stdout.strip()
    assert state == "healthy"
    status, body = _call(ele.name, "http://127.0.0.1:8090/health")
    assert status == 200 and json.loads(body)["service_version"] == "2.2.0", body
    logs = _docker("logs", ele.name)
    print(f"\n{logs.stderr.strip()}\n{body.strip()}")
    assert "ele-parse: children are locked (landlock abi " in logs.stderr


@pytest.mark.parametrize("mode", ["locked", "unlocked"])
def test_every_row_of_the_threat_table_is_refused_in_a_locked_child(
    box: _Box, stage: Path, mode: str
) -> None:
    own, other = (f"{_STAGE}/{_make_pdf(stage)}" for _ in range(2))
    done = _docker("exec", box.name, "python", "-c", _ROWS_PARENT, _ROWS_CHILD, mode, own, other)
    report = json.loads(done.stdout)
    assert report["code"] == 0, report["stderr"]
    found = json.loads(report["stdout"])["result"]
    print(f"\n{mode}: {found} victim={report['victim']}")
    column = 0 if mode == "locked" else 1
    assert found == {row: outcomes[column] for row, outcomes in _ROWS.items()}
    # alive when locked; unlocked, SIGUSR1 reaches it through fcntl
    assert report["victim"] == (None if mode == "locked" else -10)


@pytest.mark.parametrize("op", ["extract", "render"])
def test_the_frame_operations_work_over_http_under_the_lock(
    box: _Box, stage: Path, op: str
) -> None:
    """``summary`` and ``pages`` are covered above; these two answer a binary frame."""
    name = _make_pdf(stage)
    request: dict[str, object] = (
        {"file": name, "pages": [1, 2]}
        if op == "extract"
        else {"file": name, "page": 1, "levels": [0, 1]}
    )
    url = f"http://127.0.0.1:8090/v1/documents/{op}"
    done = _docker("exec", box.name, "python", "-c", _HTTP_BYTES, url, json.dumps(request))
    status, _, encoded = done.stdout.partition(" ")
    blob = base64.b64decode(encoded)
    assert status == "200", blob[:300]
    frame = frames.decode(blob, op=op)
    names = [part.name for part in frame.parts]
    print(f"\n{op}: {len(blob)} bytes, {names}")
    assert frame.header["service_version"] == "2.2.0"
    if op == "extract":
        assert names == ["p1.json", "p1.epp1", "p2.json", "p2.epp1"]
        pages = [json.loads(part.data) for part in frame.parts if part.kind == "page_json"]
        assert all("failed" not in page for page in pages)
    else:
        assert names and all(part.data.startswith(b"\x89PNG") for part in frame.parts)


# every call allowed but Landlock's three, which answer ENOSYS as a kernel without them does
_NO_LANDLOCK_PROFILE = {
    "defaultAction": "SCMP_ACT_ALLOW",
    "syscalls": [
        {
            "names": ["landlock_create_ruleset", "landlock_add_rule", "landlock_restrict_self"],
            "action": "SCMP_ACT_ERRNO",
            "errnoRet": 38,
        }
    ],
}
# The service's own ``main`` with every bind reported, then (the control that the report works)
# the server it would have made.
_WATCH_BIND = """
import sys
sys.addaudithook(lambda event, args: event == "socket.bind" and sys.stderr.write("BOUND\\n"))
from services.ele_parse.__main__ import main
code = main([])
sys.stderr.write(f"main returned {code}\\n")
from services.ele_parse.app import Config, make_server
make_server(Config.from_env()).server_close()
sys.exit(code)
"""


@pytest.mark.parametrize("command", ["the image's own", "watched"])
def test_without_landlock_the_container_exits_78_and_opens_no_port(
    tmp_path: Path, command: str
) -> None:
    profile = tmp_path / "no-landlock.json"
    profile.write_text(json.dumps(_NO_LANDLOCK_PROFILE))
    name = f"ele-parse-harness-{secrets.token_hex(4)}"
    try:
        done = _docker(
            "run", "--pull", "never", "--label", _LABEL, "--name", name, "--network", "none",
            "--user", "10001:10001", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--security-opt", f"seccomp={profile}",
            "--tmpfs", "/tmp:size=64m", "--pids-limit", "64",
            "--memory", "3g", "--cpus", "2.0",
            _IMAGE, *(("python", "-c", _WATCH_BIND) if command == "watched" else ()),
            check=False, timeout=60,
        )  # fmt: skip
    finally:
        _docker("rm", "-f", name, check=False)
    print(f"\n{command}: exit {done.returncode}\n{done.stderr.strip()}")
    assert done.returncode == 78, done.stderr
    assert "children cannot be locked" in done.stderr and "landlock abi 0" in done.stderr
    assert "children are locked" not in done.stderr
    if command == "watched":
        before, _, after = done.stderr.partition("main returned 78")
        assert "BOUND" not in before and "BOUND" in after, done.stderr
