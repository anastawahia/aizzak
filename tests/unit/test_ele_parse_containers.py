"""Throwaway-container harness for the ``ele-parse`` isolation (INC-1 S9, O10, INC1-AC-9).

Runs the REAL image with the same hardening flags ``docker-compose.yml`` gives it, on a network
of its own that is ``--internal``, and measures what the box allows. Opt-in, like
``test_public_file_links_containers.py``: the whole module is skipped unless ALL hold:

* ``RUN_ELE_PARSE_CONTAINER_TEST=1``;
* ``docker`` is on ``PATH``;
* the image ``aizzak/ele-parse:dev`` (or the one ``ELE_PARSE_TEST_IMAGE`` names) is already
  built (``docker build -f services/ele_parse/Dockerfile -t aizzak/ele-parse:dev .``). Every
  container is started with ``--pull never``.

The tests with models (AC-C-13) are skipped unless ``ELE_PARSE_TEST_MODELS_DIR`` names a
directory with ``models.json`` and its files, as for the ``live_ocr`` tests: no model is in the
repository or in the image. They are copied to a temporary directory and mounted read-only.

The CPU, memory and process limits and the environment are READ from the Compose service, so the
box under test is the box that is declared.

Topology: one ``--internal`` network, one ``ele-parse`` container on it, and a probe container on
the same network (the worker's stand-in). Nothing is attached to the live stack's networks, no
named volume is created (the stage is a read-only bind mount of ``tmp_path``), no port is
published. Cleanup removes every container and network carrying this run's label; it never uses
``-v``, ``prune`` or ``down -v``.

What it proves (LLD 5.2): no route out (``1.1.1.1:53`` fails), no write to ``/`` or to the stage,
``id -u`` is not 0, no secret in the environment, a path outside the root or ``../`` is refused,
a heavy request is killed by the limit rather than served, and the probe on the internal
network can reach the service by name.

And recognition in the real image (``inc-2/pr-c/design.md``, AC-C-13): healthy with
``recognizer: null`` and 503 without models; with them mounted, ``extract`` with recognition and
``scan`` read drawn text from locked children, whose threads stay far under the process limit;
a wrong model stops the container with exit 65, a setting out of range with 78.

And the lock of the child in the real image (``inc-2/pr-b3/design.md``, AC-B3-13): the service
becomes healthy, a locked child is refused one attempt from each row of section 3.1 (an unlocked
child in the same container is not), the four operations work over HTTP, and under a seccomp
profile without Landlock the container exits 78 and binds no socket.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import yaml
from services.ele_parse import SERVICE_VERSION, frames

from tests.unit.test_ele_parse_lines import _text
from tests.unit.test_electrical_pr_c_rework2 import _fonts_pdf

_IMAGE = os.environ.get("ELE_PARSE_TEST_IMAGE", "aizzak/ele-parse:dev")
_LABEL = "aizzak.harness=ele-parse-containers"
_STAGE = "/var/lib/aizzak/ele-stage"
_MODELS = "/app/models"
_SITE = "/usr/local/lib/python3.12/site-packages"
_ROOT = Path(__file__).resolve().parents[2]


def _compose_service() -> dict[str, object]:
    loaded = yaml.safe_load((_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    service = loaded["services"]["ele-parse"]
    assert isinstance(service, dict)
    return service


def _fallback(value: object) -> str:
    """``${KEY:-fallback}`` -> ``fallback``; a plain value stays."""
    text = str(value)
    return text.partition(":-")[2].removesuffix("}") if text.startswith("${") else text


def _compose_flags() -> list[str]:
    """The limits and the environment Compose gives the service, as ``docker run`` flags."""
    service = _compose_service()
    limits = service["deploy"]["resources"]["limits"]  # type: ignore[index]
    flags = [
        "--pids-limit", str(limits["pids"]),
        "--memory", _fallback(limits["memory"]),
        "--cpus", _fallback(limits["cpus"]),
    ]  # fmt: skip
    for key, value in service["environment"].items():  # type: ignore[attr-defined]
        flags += ["-e", f"{key}={_fallback(value)}"]
    return flags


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
            "-v", f"{self.stage}:{_STAGE}:ro",
            *_compose_flags(),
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
import ctypes, errno, fcntl, json, os, signal, socket, sys, threading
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
    except RuntimeError:  # how Python says that no thread could be started
        return "REFUSED"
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
    if request.get("recognize"):  # sealed by now: nothing more may start or filter itself
        nothing = ctypes.create_string_buffer(16)  # struct sock_fprog of no instruction
        actions = {
            "a new thread": lambda: threading.Thread(target=int).start(),
            "another filter": lambda: raw(317, 277, 1, 0, nothing),  # seccomp(SET_MODE_FILTER)
            **actions,
        }
    return {key: attempt(action) for key, action in actions.items()}


child.handle = lambda request, engine=None: {
    "ok": True,
    "result": probes(request) | ({"engine": type(engine).__name__} if engine else {}),
}
if sys.argv[1] == "unlocked":
    lockdown.lock = lambda *args, **kwargs: None
    lockdown.seal = lambda: None  # since 2.3.0 a child with --threads seals itself too
    # --threads leaves RLIMIT_NPROC alone, so that the control can fork
    extra = ["--threads"]
elif sys.argv[1] == "recognising":
    extra = ["--threads"]
else:
    extra = []
sys.exit(child.main(["--memory-mb", "1024", "--cpu-seconds", "30", *extra]))
"""
# Inside the container: a neighbour of the same user, then the child, as the server starts one.
_ROWS_PARENT = """
import json, subprocess, sys, time
from services.ele_parse import sandbox

program, mode, own, other, more = sys.argv[1:6]
victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
try:
    done = subprocess.run(
        [sys.executable, "-c", program, mode],
        input=json.dumps(
            {"op": "probe", "path": own, "other": other, "victim": victim.pid} | json.loads(more)
        ),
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
    health = json.loads(body)
    assert status == 200 and health["service_version"] == SERVICE_VERSION == "2.3.0", body
    assert health["recognizer"] is None and health["detector"] is None, body
    logs = _docker("logs", ele.name)
    print(f"\n{logs.stderr.strip()}\n{body.strip()}")
    assert "ele-parse: children are locked (landlock abi " in logs.stderr


@pytest.mark.parametrize("mode", ["locked", "unlocked"])
def test_every_row_of_the_threat_table_is_refused_in_a_locked_child(
    box: _Box, stage: Path, mode: str
) -> None:
    own, other = (f"{_STAGE}/{_make_pdf(stage)}" for _ in range(2))
    done = _docker(
        "exec", box.name, "python", "-c", _ROWS_PARENT, _ROWS_CHILD, mode, own, other, "{}"
    )  # fmt: skip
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
    assert frame.header["service_version"] == "2.3.0"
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
            "--tmpfs", "/tmp:size=64m", *_compose_flags(),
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


# ------------------------------------------------------------ AC-C-13: recognition in the image
_DRAWN = ["X12EK", "=A1+K5", "K1-X2", "-K5", "EF27"]


def _models_source() -> Path | None:
    directory = os.environ.get("ELE_PARSE_TEST_MODELS_DIR")
    return Path(directory) if directory and (Path(directory) / "models.json").is_file() else None


_NEEDS_MODELS = pytest.mark.skipif(
    _models_source() is None, reason="set ELE_PARSE_TEST_MODELS_DIR (models.json and its files)"
)


def _copy_models(target: Path) -> Path:
    """A copy the container's user can read, to mount (and to damage)."""
    source = _models_source()
    assert source is not None
    shutil.copytree(source, target, dirs_exist_ok=True)
    target.chmod(0o755)
    for item in target.iterdir():
        item.chmod(0o644)
    return target


def _make_drawn_pdf(stage: Path) -> str:
    """Page 1: lines drawn as strokes. Page 2: the picture of two lines, as a scan has them."""
    pymupdf = pytest.importorskip("pymupdf")
    workspace, document = str(uuid.uuid4()), str(uuid.uuid4())
    directory = stage / workspace
    directory.mkdir(mode=0o755)
    with pymupdf.open() as source:
        sheet = source.new_page(width=300, height=100)
        sheet.insert_text((20, 30), "TERMINAL STRIP X12", fontsize=12)
        sheet.insert_text((20, 70), "24VDC SUPPLY -K5", fontsize=12)
        picture = sheet.get_pixmap(dpi=200)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=400)
        for row, text in enumerate(_DRAWN):
            _text(page, (100, 50 + 30 * row), text)
        pdf.new_page(width=600, height=400).insert_image(
            pymupdf.Rect(0, 0, 300, 100), pixmap=picture
        )
        target = directory / f"{document}.pdf"
        pdf.save(target)
    target.chmod(0o644)
    return f"{workspace}/{document}.pdf"


def _extract_recognised(container: str, name: str) -> dict[str, object]:
    url = "http://127.0.0.1:8090/v1/documents/extract"
    request = {"file": name, "pages": [1], "recognize": True}
    done = _docker("exec", container, "python", "-c", _HTTP_BYTES, url, json.dumps(request))
    status, _, encoded = done.stdout.partition(" ")
    blob = base64.b64decode(encoded)
    assert status == "200", blob[:300]
    page = json.loads(frames.decode(blob, op="extract").parts[0].data)
    assert "failed" not in page, page
    return page


def _scan(container: str, name: str) -> tuple[int, str]:
    body = {"file": name, "page": 2, "regions": [{"id": "a", "box": [0, 0, 600, 400]}]}
    return _call(container, "http://127.0.0.1:8090/v1/documents/scan", body)


def test_without_a_model_recognition_and_scan_are_503_and_the_rest_works(
    box: _Box, stage: Path
) -> None:
    name = _make_drawn_pdf(stage)
    health = json.loads(_call(box.name, "http://127.0.0.1:8090/health")[1])
    assert health["recognizer"] is None and health["detector"] is None
    url = "http://127.0.0.1:8090/v1/documents/extract"
    status, body = _call(box.name, url, {"file": name, "pages": [1], "recognize": True})
    assert (status, json.loads(body)["code"]) == (503, "recognizer_unavailable"), body
    status, body = _scan(box.name, name)
    assert (status, json.loads(body)["code"]) == (503, "recognizer_unavailable"), body
    found = _docker("exec", box.name, "sh", "-c", f"ls {_MODELS} 2>/dev/null", check=False)
    assert found.stdout == "", "the image must carry no model"
    done = _docker("exec", box.name, "find", "/", "-xdev", "-iname", "*.onnx", check=False)
    # ONNX Runtime's wheel carries three toy example graphs; no model of this service is there
    assert sorted(done.stdout.split()) == [
        f"{_SITE}/onnxruntime/datasets/{name}.onnx" for name in ("logreg_iris", "mul_1", "sigmoid")
    ], done.stdout


@pytest.fixture(scope="module")
def models_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _copy_models(tmp_path_factory.mktemp("ele-models"))


@pytest.fixture(scope="module")
def reader(network: str, stage: Path, models_dir: Path) -> Iterator[_Box]:
    """A box with the models mounted read-only, at the most threads the service allows."""
    ele = _Box(f"ele-parse-harness-{secrets.token_hex(4)}", network, stage)
    ele.start("-v", f"{models_dir}:{_MODELS}:ro", ELE_PARSE_OCR_THREADS="4")
    try:
        yield ele
    finally:
        _docker("rm", "-f", ele.name, check=False)


@_NEEDS_MODELS
def test_with_the_models_mounted_drawn_text_is_read_and_a_region_scanned(
    reader: _Box, stage: Path, models_dir: Path
) -> None:
    declared = json.loads((models_dir / "models.json").read_text(encoding="utf-8"))
    health = json.loads(_call(reader.name, "http://127.0.0.1:8090/health")[1])
    assert health["recognizer"]["model_sha256"] == declared["recognizer"]["sha256"]
    assert health["detector"]["model_sha256"] == declared["detector"]["sha256"]
    write = _docker("exec", reader.name, "sh", "-c", f"touch {_MODELS}/probe", check=False)
    assert write.returncode != 0, "the models must be read-only"
    assert "children are locked (landlock abi " in _docker("logs", reader.name).stderr
    name = _make_drawn_pdf(stage)
    page = _extract_recognised(reader.name, name)
    read = sorted(line["text"] for line in page["lines"])  # type: ignore[attr-defined]
    status, body = _scan(reader.name, name)
    assert status == 200, body
    (region,) = json.loads(body)["regions"]
    scanned = sorted(line["text"] for line in region["lines"])
    print(f"\nextract: {read} {page['stats']}\nscan: {scanned}")
    assert read == sorted(_DRAWN)
    assert scanned == ["24VDC SUPPLY -K5", "TERMINAL STRIP X12"]


# Every task of the container while requests run: the cgroup's own count and its peak, the times
# the limit refused one, and the most threads any one child had.
_SAMPLER = """
import base64, glob, json, sys, threading, time, urllib.request

name, seen, done = sys.argv[1], {}, []


def post(path, body):
    request = urllib.request.Request(
        "http://127.0.0.1:8090" + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=200) as answer:
        answer.read()
        done.append(answer.status)


calls = [
    ("/v1/documents/extract", {"file": name, "pages": [1], "recognize": True}),
    ("/v1/documents/scan",
     {"file": name, "page": 2, "regions": [{"id": "a", "box": [0, 0, 600, 400]}]}),
]
threads = [threading.Thread(target=post, args=call) for call in calls]
for thread in threads:
    thread.start()
while any(thread.is_alive() for thread in threads):
    for path in glob.glob("/proc/[0-9]*"):
        try:
            with open(path + "/cmdline", "rb") as handle:
                if b"services.ele_parse.child" not in handle.read():
                    continue
            with open(path + "/status") as handle:
                count = int(handle.read().split("Threads:")[1].split()[0])
        except (OSError, IndexError):
            continue
        seen[path] = max(seen.get(path, 0), count)
    time.sleep(0.002)


def cgroup(name):
    with open("/sys/fs/cgroup/" + name) as handle:
        return handle.read().split()


print(json.dumps({"statuses": done, "child_threads": sorted(seen.values()),
                  "pids_max": cgroup("pids.max")[0], "pids_peak": int(cgroup("pids.peak")[0]),
                  "refused": int(dict(zip(*[iter(cgroup("pids.events"))] * 2))["max"])}))
"""


@_NEEDS_MODELS
def test_the_threads_of_two_recognising_children_stay_under_the_process_limit(
    reader: _Box, stage: Path
) -> None:
    name = _make_drawn_pdf(stage)
    done = _docker("exec", reader.name, "python", "-c", _SAMPLER, name, timeout=300)
    report = json.loads(done.stdout)
    print(f"\n{report}")
    assert report["statuses"] == [200, 200]
    limit = _compose_service()["deploy"]["resources"]["limits"]["pids"]  # type: ignore[index]
    assert report["pids_max"] == str(limit)
    assert report["refused"] == 0 and report["pids_peak"] < limit
    # threads were really started (the sampler saw a child with more than one)
    assert max(report["child_threads"]) > 1, report


@_NEEDS_MODELS
def test_every_row_is_refused_in_a_recognising_child_after_the_seal(
    reader: _Box, stage: Path
) -> None:
    own, other = (f"{_STAGE}/{_make_pdf(stage)}" for _ in range(2))
    more = json.dumps({"recognize": True, "models_dir": _MODELS, "ocr_threads": 2})
    done = _docker(
        "exec", reader.name, "python", "-c", _ROWS_PARENT, _ROWS_CHILD, "recognising",
        own, other, more,
    )  # fmt: skip
    report = json.loads(done.stdout)
    assert report["code"] == 0, report["stderr"]
    found = json.loads(report["stdout"])["result"]
    print(f"\nrecognising: {found} victim={report['victim']}")
    assert found.pop("engine") == "Engine"  # the sessions were built under the lock
    expected = {row: outcomes[0] for row, outcomes in _ROWS.items()}
    assert found == expected | {"a new thread": "REFUSED", "another filter": "ENOSYS"}
    assert report["victim"] is None


def _run_to_exit(*options: str) -> subprocess.CompletedProcess[str]:
    """``docker run`` in the foreground for a container that must not serve."""
    name = f"ele-parse-harness-{secrets.token_hex(4)}"
    try:
        return _docker(
            "run", "--pull", "never", "--label", _LABEL, "--name", name, "--network", "none",
            "--user", "10001:10001", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--tmpfs", "/tmp:size=64m",
            *_compose_flags(), *options, _IMAGE,
            check=False, timeout=90,
        )  # fmt: skip
    finally:
        _docker("rm", "-f", name, check=False)


def _flip_a_byte(directory: Path) -> None:
    data = bytearray((directory / "rec.onnx").read_bytes())
    data[len(data) // 2] ^= 0xFF
    (directory / "rec.onnx").write_bytes(data)


def _wrong_charset(directory: Path) -> None:
    declared = json.loads((directory / "models.json").read_text(encoding="utf-8"))
    declared["recognizer"]["charset_sha256"] = "0" * 64
    (directory / "models.json").write_text(json.dumps(declared), encoding="utf-8")


def _not_a_model(directory: Path) -> None:
    """A file with the right hash that ONNX Runtime refuses: only the child can find it."""
    (directory / "rec.onnx").write_bytes(b"not a model")
    declared = json.loads((directory / "models.json").read_text(encoding="utf-8"))
    declared["recognizer"]["sha256"] = hashlib.sha256(b"not a model").hexdigest()
    (directory / "models.json").write_text(json.dumps(declared), encoding="utf-8")


@_NEEDS_MODELS
@pytest.mark.parametrize(
    ("damage", "said"),
    [
        (_flip_a_byte, "does not have the hash"),
        (_wrong_charset, "character list"),
        (_not_a_model, "onnxruntime refuses a model"),
    ],
)
def test_a_wrong_model_stops_the_container_with_65(
    tmp_path: Path, damage: Callable[[Path], None], said: str
) -> None:
    directory = _copy_models(tmp_path / "models")
    damage(directory)
    done = _run_to_exit("-v", f"{directory}:{_MODELS}:ro")
    print(f"\n{damage.__name__}: exit {done.returncode}\n{done.stderr.strip()}")
    assert done.returncode == 65, done.stderr
    assert "bad models: " in done.stderr and said in done.stderr, done.stderr


def test_a_setting_out_of_range_stops_the_container_with_78() -> None:
    done = _run_to_exit("-e", "ELE_PARSE_OCR_THREADS=9")
    print(f"\nexit {done.returncode}\n{done.stderr.strip()}")
    assert done.returncode == 78, done.stderr
    assert "ELE_PARSE_OCR_THREADS must be an integer from 1 to 4" in done.stderr
