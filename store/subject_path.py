from __future__ import annotations


def split_subject(v: str) -> tuple[str, str]:
    head, sep, tail = v.partition(":")
    if not sep or len(head) < 2 or "/" in head:
        return "", v
    return head.lower(), tail


def normalize_subject_path(v) -> str:
    repo, path = split_subject(str(v or "").strip().replace("\\", "/"))
    while path.startswith("./"):
        path = path[2:]
    path = path.strip().lstrip("/")
    return f"{repo}:{path}" if repo and path else path
