"""The models of the recogniser: ``models.json`` and the files it names, checked by their hash
(``inc-2/pr-c/design.md`` 3.3). Standard library only: the server reads this too.

``ELE_PARSE_MODELS_DIR`` holds::

    {"schema": 1,
     "recognizer": {"name": "...", "file": "rec.onnx", "sha256": "<hex64>",
                    "charset_file": null, "charset_sha256": "<hex64>"},
     "detector": {"name": "...", "file": "det.onnx", "sha256": "<hex64>"}}    # or null

``charset_file`` is for a model that does not carry its character list; ``null`` says the list is
in the model's metadata (``character``), which only the child can read. ``charset_sha256`` is the
hash of the list's lines joined with ``\\n``.

No directory or no ``models.json`` means no recogniser. A ``models.json`` with anything wrong in
it, or anything beside it that it does not name (a file, a directory, a link, hidden or not), is
a ``ModelsError``: the service does not start. A model may keep weights in a file of its own,
which no hash here would cover. Nothing is ever fetched: there is no address
here and no client.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

SCHEMA: Final = 1
FILE_NAME: Final = "models.json"
MAX_JSON_BYTES: Final = 64 * 1024
MAX_CHARSET_BYTES: Final = 1024 * 1024
MAX_NAME_CHARS: Final = 128
_HEX64: Final = re.compile(r"[0-9a-f]{64}", re.ASCII)
_PLAIN_NAME: Final = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", re.ASCII)
_BLOCK: Final = 1024 * 1024


class ModelsError(Exception):
    """The models directory is wrong; the text is one line and names no more than a file or key."""


@dataclass(frozen=True, slots=True)
class Recognizer:
    name: str
    path: Path
    sha256: str
    charset_path: Path | None
    charset_sha256: str


@dataclass(frozen=True, slots=True)
class Detector:
    name: str
    path: Path
    sha256: str


@dataclass(frozen=True, slots=True)
class Models:
    recognizer: Recognizer
    detector: Detector | None


def _object(value: object, keys: Sequence[str], where: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ModelsError(f"{where} must hold exactly: {', '.join(keys)}")
    return value


def _name(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.isprintable() or not value.strip():
        raise ModelsError(f"{where}.name must be a printable string")
    if len(value) > MAX_NAME_CHARS:
        raise ModelsError(f"{where}.name is too long")
    return value


def _digest(value: object, where: str) -> str:
    if not isinstance(value, str) or _HEX64.fullmatch(value) is None:
        raise ModelsError(f"{where} must be 64 lower-case hexadecimal digits")
    return value


def _file(directory: Path, value: object, where: str) -> Path:
    if not isinstance(value, str) or _PLAIN_NAME.fullmatch(value) is None:
        raise ModelsError(f"{where} must be a plain file name")
    path = directory / value
    # a link could leave the directory, which is all a locked child may read of the models
    if path.is_symlink() or not path.is_file():
        raise ModelsError(f"{where}: no such regular file: {value}")
    return path


def _no_other(models_dir: Path, named: Sequence[Path]) -> None:
    """Nothing lies in the directory but ``models.json`` and the files it names."""
    expected = {FILE_NAME, *(path.name for path in named)}
    try:
        others = sorted(entry.name for entry in models_dir.iterdir() if entry.name not in expected)
    except OSError as exc:
        raise ModelsError(f"the models directory cannot be listed ({type(exc).__name__})") from None
    if others:
        # !a: a name may hold anything, and the message is one line
        raise ModelsError(f"{FILE_NAME} does not name {others[0][:MAX_NAME_CHARS]!a}")


def read(models_dir: Path) -> Models | None:
    """What ``models.json`` of ``models_dir`` says; ``None`` when there is none. The files it
    names exist; their hashes are not compared here (``verify``, ``load``)."""
    source = models_dir / FILE_NAME
    try:
        with source.open("rb") as handle:
            raw = handle.read(MAX_JSON_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise ModelsError(f"{FILE_NAME} cannot be read ({type(exc).__name__})") from None
    if len(raw) > MAX_JSON_BYTES:
        raise ModelsError(f"{FILE_NAME} is too big")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ModelsError(f"{FILE_NAME} is not JSON") from None
    top = _object(data, ("schema", "recognizer", "detector"), FILE_NAME)
    if top["schema"] != SCHEMA or isinstance(top["schema"], bool):
        raise ModelsError(f"schema must be {SCHEMA}")
    rec = _object(
        top["recognizer"],
        ("name", "file", "sha256", "charset_file", "charset_sha256"),
        "recognizer",
    )
    charset = rec["charset_file"]
    recognizer = Recognizer(
        name=_name(rec["name"], "recognizer"),
        path=_file(models_dir, rec["file"], "recognizer.file"),
        sha256=_digest(rec["sha256"], "recognizer.sha256"),
        charset_path=None
        if charset is None
        else _file(models_dir, charset, "recognizer.charset_file"),
        charset_sha256=_digest(rec["charset_sha256"], "recognizer.charset_sha256"),
    )
    detector = None
    if top["detector"] is not None:
        det = _object(top["detector"], ("name", "file", "sha256"), "detector")
        detector = Detector(
            name=_name(det["name"], "detector"),
            path=_file(models_dir, det["file"], "detector.file"),
            sha256=_digest(det["sha256"], "detector.sha256"),
        )
    named = [recognizer.path]
    if recognizer.charset_path is not None:
        named.append(recognizer.charset_path)
    if detector is not None:
        named.append(detector.path)
    _no_other(models_dir, named)
    return Models(recognizer, detector)


def load(path: Path, sha256: str) -> bytes:
    """The bytes of a model, with the hash ``models.json`` gives. A session is built from these
    very bytes, so nothing changes between the check and the use."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ModelsError(f"{path.name} cannot be read ({type(exc).__name__})") from None
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ModelsError(f"{path.name} does not have the hash in {FILE_NAME}")
    return data


def charset_lines(text: str, sha256: str) -> list[str]:
    """The characters of a model, one per line, with the hash ``models.json`` gives."""
    lines = text.splitlines()
    if hashlib.sha256("\n".join(lines).encode()).hexdigest() != sha256:
        raise ModelsError(f"the character list does not have the hash in {FILE_NAME}")
    return lines


def read_charset(path: Path, sha256: str) -> list[str]:
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_CHARSET_BYTES + 1)
        if len(raw) > MAX_CHARSET_BYTES:
            raise ModelsError(f"{path.name} is too big")
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ModelsError(f"{path.name} cannot be read ({type(exc).__name__})") from None
    return charset_lines(text, sha256)


def _check(path: Path, sha256: str) -> None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            while block := handle.read(_BLOCK):
                digest.update(block)
    except OSError as exc:
        raise ModelsError(f"{path.name} cannot be read ({type(exc).__name__})") from None
    if digest.hexdigest() != sha256:
        raise ModelsError(f"{path.name} does not have the hash in {FILE_NAME}")


def verify(models_dir: Path) -> Models | None:
    """``read``, with the hash of every file compared: the server's check at start. A character
    list that is inside its model is checked by the child that reads the model."""
    found = read(models_dir)
    if found is None:
        return None
    _check(found.recognizer.path, found.recognizer.sha256)
    if found.recognizer.charset_path is not None:
        read_charset(found.recognizer.charset_path, found.recognizer.charset_sha256)
    if found.detector is not None:
        _check(found.detector.path, found.detector.sha256)
    return found
