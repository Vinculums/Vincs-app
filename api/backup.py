# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path

from store.synced_copy import copy_file_preserve_meta, copy_tree


def make_backup(store, out_dir: str | Path, *, packs_dir: str | Path | None = None,
                profile_path: str | Path | None = None) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    from store.backend import operation
    snap = operation(store, "snapshot")
    if snap is None:
        raise NotImplementedError("this store is backed up with its engine's own tools")
    store_dest = snap(str(out))

    included: dict[str, str] = {"store": store_dest}

    if packs_dir is not None:
        src = Path(packs_dir)
        if src.is_dir():
            dest = out / "packs"
            copy_tree(src, dest, dirs_exist_ok=True)
            included["packs"] = str(dest)

    if profile_path is not None:
        src = Path(profile_path)
        if src.is_file():
            dest = out / src.name
            copy_file_preserve_meta(src, dest)
            included["profile"] = str(dest)

    return {"archive": str(out), "included": included}
