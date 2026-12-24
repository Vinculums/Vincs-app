# -*- mode: python -*-
import pathlib, sys

from PyInstaller.utils.hooks import collect_all

ROOT = pathlib.Path(SPECPATH).parent

VERSION_FILE = str(ROOT / "packaging" / "version_info.txt") if sys.platform == "win32" else None

DATAS, BINARIES, DRIVER_HIDDEN = collect_all("ladybug")
DATAS.append((str(ROOT / "vinc_mcp" / "host_adapters" / "*.json"), "vinc_mcp/host_adapters"))

try:
    PDF_DATAS, PDF_BINARIES, PDF_HIDDEN = collect_all("pypdf")
except Exception:
    PDF_DATAS, PDF_BINARIES, PDF_HIDDEN = [], [], []
DATAS += PDF_DATAS
BINARIES += PDF_BINARIES
DRIVER_HIDDEN = list(DRIVER_HIDDEN) + list(PDF_HIDDEN)

try:
    NEO_DATAS, NEO_BINARIES, NEO_HIDDEN = collect_all("neo4j")
except Exception:
    NEO_DATAS, NEO_BINARIES, NEO_HIDDEN = [], [], []
DATAS += NEO_DATAS
BINARIES += NEO_BINARIES
DRIVER_HIDDEN = list(DRIVER_HIDDEN) + list(NEO_HIDDEN)

_extroot = pathlib.Path.home() / ".lbdb" / "extension"
for _ext in ("vector", "fts", "algo"):
    _m = sorted(_extroot.glob(f"*/*/{_ext}/lib{_ext}.lbug_extension"))
    if _m:
        DATAS.append((str(_m[-1]), "lbug_extensions"))
if sum(1 for d in DATAS if d[1] == "lbug_extensions") < 3:
    raise SystemExit(
        "확장 번들 누락(G0). 빌드 전 파이썬으로 "
        "`import ladybug; c=ladybug.Connection(ladybug.Database('t')); "
        "[c.execute(f'INSTALL {e}') for e in ('vector','fts','algo')]` 실행해 "
        "~/.lbdb/extension 를 채우세요.")

def _openssl3_binaries():
    import os
    if sys.platform == "win32":
        names = ("libssl-3-x64.dll", "libcrypto-3-x64.dll")
        dirs = [os.environ.get("VINC_OPENSSL_DIR", ""),
                r"C:\Program Files\OpenSSL\bin",
                r"C:\Program Files\OpenSSL-Win64\bin",
                r"C:\Program Files\Git\mingw64\bin"]
    elif sys.platform == "darwin":
        names = ("libssl.3.dylib", "libcrypto.3.dylib")
        dirs = [os.environ.get("VINC_OPENSSL_DIR", ""),
                "/opt/homebrew/opt/openssl@3/lib", "/usr/local/opt/openssl@3/lib"]
    else:
        return []
    for d in dirs:
        if d and all((pathlib.Path(d) / n).is_file() for n in names):
            return [(str(pathlib.Path(d) / n), ".") for n in names]
    raise SystemExit(
        f"OpenSSL 3 을 찾지 못했다({', '.join(names)}). ladybug 0.19.0 부터 휠이 싣지 않으므로 "
        f"사이드카가 함께 실어야 한다 — 설치하거나 VINC_OPENSSL_DIR 로 위치를 알려 주세요. "
        f"찾아본 곳: {[d for d in dirs if d]}")

BINARIES += _openssl3_binaries()

a = Analysis(
    [str(ROOT / "packaging" / "run_sidecar.py")],
    pathex=[str(ROOT)],
    datas=DATAS,
    binaries=BINARIES,
    hiddenimports=[
        "engines.recall_ingest", *DRIVER_HIDDEN,
        "vinc_mcp.bridge", "vinc_mcp.stdio", "vinc_mcp.http_server",
        "vinc_mcp.oauth", "vinc_mcp.install",
        "vinc_mcp.remote", "vinc_mcp.hubhttp", "vinc_mcp.entitlement",
        "vinc_mcp.hub_state", "vinc_mcp.edverify",
        "vinc_mcp.roles", "vinc_mcp.host_adapters",
        "store.querybase", "vinc_rag", "vinc_rag.retrieval",
        "store.location", "store.neo4j_backend", "api.cli_storage", "api.cli_selfhost",
        "vinc_graph_algo",
    ],
    excludes=[
        "tkinter", "unittest", "pydoc", "cryptography", "OpenSSL",
        "torch", "torchvision", "torchaudio", "torch_geometric", "triton",
        "nvidia", "sympy", "onnx", "transformers", "sentence_transformers",
        "tokenizers", "safetensors", "sklearn", "scipy", "pandas", "polars",
        "pyarrow", "networkx", "matplotlib", "PIL", "IPython",
        "onnxruntime", "huggingface_hub",
    ],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas,
    name="vinc",
    console=True,
    upx=False,
    version=VERSION_FILE,
)
