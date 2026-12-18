import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from vinc import AsyncVinc, AsyncVincClient, Vinc, VincClient
except ModuleNotFoundError:
    AsyncVinc = AsyncVincClient = Vinc = VincClient = None


def run_cli(*args, extra_env=None):
    with tempfile.TemporaryDirectory() as cwd:
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("VINC_") and key not in {"PYTHONHOME", "PYTHONPATH"}}
        env.update(extra_env or {})
        return subprocess.run([sys.executable, "-I", "-m", "vinc", *args],
                              cwd=cwd, env=env, capture_output=True, text=True, timeout=30)


def test_client_aliases_and_module_isolation():
    assert Vinc is VincClient
    assert AsyncVinc is AsyncVincClient
    assert "api" not in sys.modules
    assert "store" not in sys.modules
    assert "langgraph" not in sys.modules


def test_cli_help_and_version_without_native_engine():
    for args in [("--help",), ("search", "--help"), ("--version",),
                 ("operation", "status", "--help"), ("delete", "--help"), ("doc", "put", "--help")]:
        result = run_cli(*args)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip()
    assert run_cli("--help").stdout.startswith("usage: vinc ")


def test_installed_cli_exposes_guards_and_preview():
    deletion = run_cli("delete", "--help")
    assert all(flag in deletion.stdout for flag in ("--dry-run", "--preview-digest", "--operation-id"))
    document = run_cli("doc", "put", "--help")
    assert all(flag in document.stdout for flag in ("--expected-content-hash", "--create-only", "--operation-id"))


def test_account_cli_missing_key_is_a_stderr_failure():
    result = run_cli("--target", "account", "--json", "whoami")
    assert result.returncode != 0
    assert not result.stdout.strip()
    error = json.loads(result.stderr)
    assert error["error"]["code"] == "not_authenticated"


def test_cli_entry_point_is_installed():
    from importlib.metadata import distribution
    entry = next(e for e in distribution("vincs").entry_points if e.name == "vinc")
    assert entry.value == "vinc.cli:main"


def test_optional_integration_modules_use_the_unified_sdk():
    import importlib.util
    import vinc
    for name in ("langgraph", "agent_framework"):
        spec = importlib.util.find_spec(f"vinc.integrations.{name}")
        assert spec is not None
        assert Path(spec.origin).is_relative_to(Path(vinc.__file__).parent)


def _requirements_by_extra():
    from importlib.metadata import metadata
    meta = metadata("vincs")
    groups = {extra: set() for extra in meta.get_all("Provides-Extra") or []}
    for requirement in meta.get_all("Requires-Dist") or []:
        spec, _, marker = requirement.partition(";")
        found = re.search(r"""extra\s*==\s*["']([^"']+)["']""", marker)
        if found:
            groups.setdefault(found.group(1), set()).add(spec.strip())
    return groups


def _host_plugins():
    from importlib.metadata import distribution
    return {entry.value.split(":")[0].split(".")[2]
            for entry in distribution("vincs").entry_points
            if entry.group != "console_scripts" and entry.value.startswith("vinc.integrations.")}


def test_every_integration_has_its_extra_and_all_installs_it():
    import pkgutil
    import vinc.integrations
    modules = {info.name for info in pkgutil.iter_modules(vinc.integrations.__path__)
               if not info.name.startswith("_")}
    groups = _requirements_by_extra()
    adapters = {extra for extra in groups if extra not in {"all", "test"}}
    assert {extra.replace("-", "_") for extra in adapters} == modules
    hosted = _host_plugins()
    assert hosted <= modules, f"entry points name no adapter: {hosted - modules}"
    for extra in adapters:
        assert groups[extra] or extra.replace("-", "_") in hosted, f"extra {extra} installs nothing"
        assert groups[extra] <= groups["all"], f"all leaves out {extra}: {groups[extra] - groups['all']}"


def test_account_cli_reaches_rest_and_preserves_result():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    received = []
    expected = {"owner": "user:install-test", "scope": "personal", "spaces": []}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append((self.path, self.headers.get("Authorization")))
            body = json.dumps(expected).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = run_cli("--target", "account", "--space", "personal", "--json", "whoami",
                         extra_env={"VINC_API_URL": f"http://127.0.0.1:{server.server_port}",
                                    "VINC_API_KEY": "vinc_ro_install_test"})
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {**expected, "target": "account", "key_scope": "read"}
        assert received == [("/v1/me", "Bearer vinc_ro_install_test")]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_framework_imports_when_extras_are_installed():
    import importlib.util
    if importlib.util.find_spec("langgraph") is not None:
        from vinc.integrations.langgraph import create_vinc_tools
        tools = create_vinc_tools(Vinc(api_key="vinc_ro_install_test"))
        assert len(tools) >= 2
    if importlib.util.find_spec("agent_framework") is not None:
        from vinc.integrations.agent_framework import VincContextProvider
        provider = VincContextProvider(AsyncVinc(api_key="vinc_ro_install_test"))
        assert provider is not None


def test_pypdf_dependency_declared_and_cli_doc_put_reads_pdf(tmp_path):
    import tomllib
    here = Path(__file__).resolve()
    pyproject = here.parents[1] / "pyproject.toml" if len(here.parents) > 1 else Path("/nonexistent")
    if pyproject.is_file():
        deps = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["dependencies"]
    else:
        from importlib.metadata import metadata
        deps = metadata("vincs").get_all("Requires-Dist") or []
    assert any(dep.startswith("pypdf") for dep in deps), deps
    from pypdf import PdfWriter
    try:
        import vinc
        runtime = Path(vinc.__file__).resolve().parent / "_runtime"
    except ModuleNotFoundError:
        runtime = Path("/nonexistent")
    repo_root = next((p for p in here.parents if (p / "api" / "textextract.py").is_file()), None)
    search_root = runtime if runtime.is_dir() else repo_root
    sys.path.insert(0, str(search_root))
    try:
        from api import cli_parser, cli_tools, textextract
    finally:
        sys.path.remove(str(search_root))
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    pdf_path = tmp_path / "hardware-guide.pdf"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 200] /Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>",
        b"<< /Length 48 >>\nstream\nBT /F1 10 Tf 10 100 Td (Vinc PDF Guide) Tj ET\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for idx, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{idx} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    pdf_path.write_bytes(bytes(out))
    assert page is not None
    extracted = textextract.read_file(str(pdf_path))
    assert extracted["executed"] is True
    assert "Vinc PDF Guide" in extracted["text"]
    args = cli_parser.build_parser().parse_args(["doc", "put", "--file", str(pdf_path)])
    tool, payload, _ = cli_tools.tool_request(args)
    assert tool == "vinc_doc_put"
    assert "Vinc PDF Guide" in payload["text"]
