#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api import revstamp  # noqa: E402  (동기화 스탬핑 — S0)
from engines import domain_hierarchy  # noqa: E402  (도메인 계층 — E-1)
from store import pkns  # noqa: E402  (PK 네임스페이싱 — design A)
from store.backend import open_store  # noqa: E402
from store.config import load_config  # noqa: E402


RECALL_DIR = Path("CONTEXT/memory/recall")
ARCHIVAL_DIR = Path("CONTEXT/memory/archival/episode")
ARCHIVE_DAYS = 30

DEFAULT_OWNER = "tenant:shared"

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _load_dotenv() -> None:
    env_candidates = [
        Path(".env"),
    ]
    for env_path in env_candidates:
        if env_path.exists():
            try:
                from dotenv import load_dotenv  # type: ignore
                load_dotenv(env_path, override=False)
                print(f"[INFO] .env 로드: {env_path.resolve()}")
            except ImportError:
                for line in env_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        key, _, val = line.partition("=")
                        key = key.strip()
                        val = val.strip().strip('"').strip("'")
                        os.environ.setdefault(key, val)
            return


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="recall 세션 로그 → 스토어 :Episode 적재 + Archival 이관",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
예시:
  # 전체 recall 세션을 스토어에 적재 (dry-run)
  python recall_ingest.py --dry-run

  # 실제 적재
  python recall_ingest.py

  # 30일 경과 파일 archival/ 로 이관 (dry-run)
  python recall_ingest.py --migrate --dry-run

  # 이관 + 적재 동시 실행
  python recall_ingest.py --migrate
        """,
    )
    p.add_argument("--migrate", action="store_true",
                   help=f"{ARCHIVE_DAYS}일 경과 파일을 archival/episode/ 로 이동")
    p.add_argument("--dry-run", action="store_true",
                   help="실제 변경 없이 파싱·이동 대상만 출력")
    return p


def _parse_frontmatter(text: str) -> dict[str, str]:
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}
    result: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            result[k.strip()] = v.strip().strip('"').strip("'")
    return result


def _parse_body_sections(text: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    body = _FRONTMATTER_RE.sub("", text, count=1)
    for line in body.splitlines():
        if line.startswith("## ") or line.startswith("### "):
            if current is not None:
                sections[current] = "\n".join(lines).strip()
            current = line.lstrip("#").strip()
            lines = []
        else:
            lines.append(line)
    if current is not None:
        sections[current] = "\n".join(lines).strip()
    return sections


def collect_session_files() -> list[tuple[Path, date]]:
    if not RECALL_DIR.exists():
        print(f"[WARN] recall 디렉토리 없음: {RECALL_DIR}", file=sys.stderr)
        return []

    result: list[tuple[Path, date]] = []
    for dir_path in sorted(RECALL_DIR.iterdir()):
        if not dir_path.is_dir():
            continue
        if not _DATE_DIR_RE.match(dir_path.name):
            continue
        try:
            dir_date = date.fromisoformat(dir_path.name)
        except ValueError:
            continue
        for md_file in sorted(dir_path.glob("*.md")):
            result.append((md_file, dir_date))

    return result


_LEARNING_SEG = re.compile(r"learning/([^/\s,+)]+)")
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*")


def _bullet_items(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        s = _BULLET_RE.sub("", line).strip()
        if s:
            out.append(s[:200])
    return out[:50]


def _primary_domain(raw: str) -> str:
    s = (raw or "").strip()
    if s.startswith("[") and s.endswith("]"):
        return s[1:-1].split(",")[0].strip().strip('"').strip("'")
    m = _LEARNING_SEG.search(s)
    if m:
        return m.group(1)
    if any(ch in s for ch in " /+("):
        return ""
    return s


def build_episode(file_path: Path, dir_date: date) -> dict[str, Any]:
    text = file_path.read_text(encoding="utf-8")
    fm = _parse_frontmatter(text)
    sections = _parse_body_sections(text)

    base_id = (
        fm.get("session_id")
        or fm.get("id")
        or re.sub(r"[^a-zA-Z0-9_-]", "_", file_path.stem)
    )
    session_id = f"{dir_date}-{base_id}"

    raw_date = fm.get("date") or fm.get("created") or str(dir_date)

    summary = (
        sections.get("세션 요약")
        or sections.get("요약")
        or sections.get("Summary")
        or fm.get("summary", "")
    )[:500]

    completed_text = sections.get("완료 항목") or sections.get("완료한 것") or ""

    patterns_text = (sections.get("발견된 패턴 후보") or sections.get("발견된 패턴")
                     or sections.get("패턴") or "")

    return {
        "episode_id": session_id,
        "title": fm.get("title") or file_path.stem,
        "date": raw_date,
        "owner_id": fm.get("owner") or os.environ.get("MEMORY_DEFAULT_OWNER", DEFAULT_OWNER),
        "tenant_id": fm.get("tenant") or os.environ.get("MEMORY_TENANT_ID", ""),
        "domain": _primary_domain(fm.get("domain") or fm.get("workspace", "")),
        "workspace": fm.get("workspace", ""),
        "mode": fm.get("mode", ""),
        "summary": summary,
        "completed_items": _bullet_items(completed_text),
        "patterns": _bullet_items(patterns_text),
        "source_file": str(file_path),
    }


def merge_episode(session, ep: dict[str, Any]) -> None:
    _owner = ep.get("owner_id") or ""
    key = pkns.compose(_owner, ep["episode_id"], normalize=False) if _owner \
        else ep["episode_id"]
    params: dict[str, Any] = {
        "episode_id": key,
        "title": ep["title"],
        "date": ep["date"],
        "owner_id": ep["owner_id"],
        "tenant_id": ep["tenant_id"],
        "domain": ep["domain"],
        "workspace": ep["workspace"],
        "mode": ep["mode"],
        "summary": ep["summary"],
        "completed_items": ep["completed_items"],
        "patterns": ep["patterns"],
        "source_file": ep["source_file"],
    }
    sets = [
        "n.title = $title", "n.date = $date", "n.owner_id = $owner_id",
        "n.tenant_id = $tenant_id", "n.domain = $domain", "n.workspace = $workspace",
        "n.mode = $mode", "n.summary = $summary",
        "n.completed_items = $completed_items", "n.patterns = $patterns",
        "n.source_file = $source_file",
    ]

    r = revstamp.session_runner(session)
    incoming = {"title": ep["title"], "date": ep["date"],
                "domain": ep["domain"], "summary": ep["summary"]}
    cur = r.run("MATCH (n:Episode) WHERE n.episode_id = $id "
                "RETURN n.rev AS rev, n.title AS title, n.date AS date, "
                "n.domain AS domain, n.summary AS summary", {"id": key})
    if not cur or revstamp.differs(cur[0], incoming):
        params["__ua"] = revstamp.hlc_now(r)
        params["__rev"] = int((cur[0].get("rev") if cur else 0) or 0) + 1
        params["__seq"] = revstamp.next_seq(r, ep.get("owner_id") or "user:local")
        sets += ["n.updated_at = $__ua", "n.rev = $__rev", "n.sync_seq = $__seq"]

    params["domain"] = domain_hierarchy.normalize(params["domain"])
    session.run(
        f"MERGE (n:Episode {{episode_id: $episode_id}}) SET {', '.join(sets)}",
        **params,
    )
    domain_hierarchy.link_node(revstamp.session_runner(session), "Episode",
                               key, params["domain"])
    if _owner:
        from store import identifiers
        identifiers.sync_node_identifiers(
            r, _owner, "episode", pkns.strip(str(ep["episode_id"])),
            title=str(ep.get("title") or ""),
            summary=str(ep.get("summary") or ""),
            props=ep.get("props"),
        )


def migrate_old_files(
    session_files: list[tuple[Path, date]],
    dry_run: bool,
) -> tuple[int, int]:
    cutoff = date.today() - timedelta(days=ARCHIVE_DAYS)
    moved = 0
    skipped = 0

    for file_path, dir_date in session_files:
        if dir_date > cutoff:
            skipped += 1
            continue

        dest_dir = ARCHIVAL_DIR / str(dir_date.year)
        dest_path = dest_dir / file_path.name

        print(f"  [이관] {file_path} → {dest_path}")
        if not dry_run:
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(file_path), str(dest_path))

            pointer_path = file_path.with_suffix(".archived.md")
            pointer_path.write_text(
                f"---\narchived_to: {dest_path}\narchived_at: {datetime.now().isoformat()}\n---\n"
                f"# Archived\n이 파일은 archival/episode/ 로 이동됐습니다.\n"
                f"경로: `{dest_path}`\n",
                encoding="utf-8",
            )
        moved += 1

    return moved, skipped


def main() -> None:
    _load_dotenv()

    args = build_parser().parse_args()

    start = time.time()

    print(f"[INFO] recall 디렉토리 탐색: {RECALL_DIR}")
    session_files = collect_session_files()
    print(f"[INFO] 발견된 세션 파일: {len(session_files)}개")

    if not session_files:
        print("[INFO] 처리할 세션 파일이 없습니다.")
        return

    episodes: list[dict[str, Any]] = []
    skip_count = 0
    for file_path, dir_date in session_files:
        try:
            ep = build_episode(file_path, dir_date)
            episodes.append(ep)
        except Exception as e:
            print(f"  [WARN] 파싱 실패 {file_path.name}: {e}", file=sys.stderr)
            skip_count += 1

    print(f"[INFO] 파싱 완료: {len(episodes)}개 (스킵: {skip_count}개)")

    if args.dry_run:
        print("\n[DRY-RUN] 파싱 결과 (실제 적재 없음):")
        for ep in episodes[:10]:
            print(f"  Episode: {ep['episode_id']} | {ep['date']} | {ep['workspace'] or '워크스페이스 미지정'}")
        if len(episodes) > 10:
            print(f"  ... 외 {len(episodes) - 10}개")
        if args.migrate:
            print(f"\n[DRY-RUN] 이관 대상 (>{ARCHIVE_DAYS}일):")
            m, s = migrate_old_files(session_files, dry_run=True)
            print(f"  이관 예정: {m}개 / 유지: {s}개")
        print("\n[DRY-RUN] 완료. --dry-run 없이 실행하면 적재됩니다.")
        return

    store = open_store(load_config())
    if store is None:
        print("[ERROR] 스토어 연결 실패 (backend/자격 확인).", file=sys.stderr)
        sys.exit(1)
    loaded = 0
    try:
        with store.session() as session:
            print("[INFO] :Episode 노드 MERGE 시작...")
            for ep in episodes:
                merge_episode(session, ep)
                loaded += 1
    finally:
        store.close()

    moved = skipped_migrate = 0
    if args.migrate:
        print(f"\n[INFO] {ARCHIVE_DAYS}일 경과 파일 archival 이관 시작...")
        moved, skipped_migrate = migrate_old_files(session_files, dry_run=False)

    elapsed = time.time() - start
    print(f"\n[완료] 소요 시간: {elapsed:.1f}초")
    print(f"[완료] :Episode 적재: {loaded}개 / 파싱 스킵: {skip_count}개")
    if args.migrate:
        print(f"[완료] archival 이관: {moved}개 / 유지({ARCHIVE_DAYS}일 미경과): {skipped_migrate}개")


if __name__ == "__main__":
    main()
