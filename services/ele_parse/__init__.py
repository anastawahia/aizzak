"""ele-parse: WireTwin's PDF inspection service (CMP-07, DEC-04, LLD 3.3.10).

A SEPARATE deployable (``services/ele_parse/Dockerfile``), never imported by ``app`` and importing
nothing from it: the dependencies are PyMuPDF (``INC1-D-8``) and, for recognition, NumPy and
ONNX Runtime (LLD 3.1.7); the server is the standard library's. It has no database, no
object-store credential and no secret. It reads the stage volume read-only and answers JSON.
Every request runs in a fresh child process under
``resource`` limits and, before it opens the file, a Landlock and seccomp lock of its own
(``lockdown.py``), so a hostile PDF can cost one bounded child and nothing else.
"""

SERVICE_VERSION = "2.3.0"
