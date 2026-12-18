from importlib.metadata import PackageNotFoundError, version


_PACKAGES = (("onnxruntime", "ort"), ("tokenizers", "tok"), ("numpy", "np"))
_ALTERNATES = {"onnxruntime": ("onnxruntime-gpu", "ort-gpu")}


def fingerprint() -> str:
    parts = []
    for package, label in _PACKAGES:
        try:
            parts.append(f"{label}={version(package)}")
        except PackageNotFoundError:
            alt = _ALTERNATES.get(package)
            try:
                if not alt:
                    return ""
                parts.append(f"{alt[1]}={version(alt[0])}")
            except PackageNotFoundError:
                return ""
    return ";".join(parts)
