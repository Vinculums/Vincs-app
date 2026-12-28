#!/bin/sh
set -e

if [ "${VINC_ROLE:-}" = "encode" ]; then
  : "${VINC_EMBED_PORT:=8791}"
  : "${VINC_EMBED_BIND:=0.0.0.0}"
  export VINC_EMBED_PORT VINC_EMBED_BIND
  echo "[entrypoint] role=encode — 인코딩 서비스만 (사이드카·MCP 없음)"
  exec python -m vinc_rag.embed.worker --serve-only --encode-port "$VINC_EMBED_PORT"
fi

DATA_DIR="${VINC_DATA_DIR:-/data/db}"
: "${VINC_MEMWATCH:=on}"
export VINC_MEMWATCH

case "$(printf '%s' "${VINC_SELF_HOSTED:-}" | tr '[:upper:]' '[:lower:]')" in
  on|1|true|yes)
    SELFHOST_DIR="${VINC_SELFHOST_STATE:-${DATA_DIR%/*}/selfhost}"
    ( umask 077; mkdir -p "$SELFHOST_DIR" )
    selfhost_secret() {
      if [ ! -s "$SELFHOST_DIR/$1" ]; then
        ( umask 077; python -c 'import secrets; print(secrets.token_urlsafe(32))' \
            > "$SELFHOST_DIR/.$1.tmp" && mv "$SELFHOST_DIR/.$1.tmp" "$SELFHOST_DIR/$1" )
        echo "[entrypoint] self-hosted: made $SELFHOST_DIR/$1" >&2
      fi
      cat "$SELFHOST_DIR/$1"
    }
    if [ -z "${VINC_SIDECAR_TOKEN:-}" ]; then
      VINC_SIDECAR_TOKEN="$(selfhost_secret sidecar-token)"
    fi
    if [ -z "${VINC_MCP_TOKEN:-}" ]; then
      VINC_MCP_TOKEN="$(selfhost_secret mcp-token)"
      echo "[entrypoint] self-hosted: the MCP access token is in $SELFHOST_DIR/mcp-token" >&2
    fi
    export VINC_SIDECAR_TOKEN VINC_MCP_TOKEN VINC_SELFHOST_STATE="$SELFHOST_DIR"
    ;;
esac
: "${VINC_SIDECAR_TOKEN:?VINC_SIDECAR_TOKEN 필수 — 사이드카/MCP 내부 인증}"

PERSIST_ROOT="${DATA_DIR%/*}"

STORE_IS_DATABASE=""
if [ -n "${VINC_DATABASE_URI:-}" ]; then
  STORE_IS_DATABASE=1
  echo "[entrypoint] 그래프 스토어: Neo4j ${VINC_DATABASE_URI} (데이터베이스 ${VINC_DATABASE_NAME:-neo4j})" \
       "— 폴더 작업본·스냅샷·차원 재구축은 건너뛴다"
fi

if [ -n "$STORE_IS_DATABASE" ] && [ "${VINC_STORE_LOCAL:-}" = "on" ]; then
  echo "[entrypoint] VINC_STORE_LOCAL=on 은 폴더 스토어에만 뜻이 있다 — 데이터베이스 위치라 무시한다" >&2
elif [ "${VINC_STORE_LOCAL:-}" = "on" ]; then
  : "${VINC_STORE_SNAPSHOT:=$DATA_DIR}"
  : "${VINC_STORE_WORK_DIR:=/var/lib/vinc}"
  mkdir -p "$VINC_STORE_WORK_DIR" 2>/dev/null \
    || echo "[entrypoint] ⚠ 작업본 경로 생성 실패: $VINC_STORE_WORK_DIR" >&2
  DATA_DIR="$VINC_STORE_WORK_DIR/$(basename "$VINC_STORE_SNAPSHOT")"
  export VINC_DATA_DIR="$DATA_DIR" VINC_STORE_SNAPSHOT
  echo "[entrypoint] 그래프 스토어: work=$DATA_DIR snapshot=$VINC_STORE_SNAPSHOT"
  case "$VINC_STORE_SNAPSHOT" in
    /data/*) : ;;
    *) echo "[entrypoint] ⚠ 스냅샷이 영속 볼륨(/data) 밖이다 —" \
            "리비전이 바뀌면 그래프가 통째로 사라진다." >&2 ;;
  esac
fi

: "${VINC_MCP_STATE_DIR:=/var/lib/vinc-mcp}"
: "${VINC_MCP_STATE_SNAPSHOT:=$PERSIST_ROOT/mcp/oauth.db}"
export VINC_MCP_STATE_DIR VINC_MCP_STATE_SNAPSHOT
mkdir -p "$VINC_MCP_STATE_DIR" 2>/dev/null \
  || echo "[entrypoint] ⚠ 작업본 경로 생성 실패: $VINC_MCP_STATE_DIR" >&2
mkdir -p "$(dirname "$VINC_MCP_STATE_SNAPSHOT")" 2>/dev/null \
  || echo "[entrypoint] ⚠ 스냅샷 경로 생성 실패: $VINC_MCP_STATE_SNAPSHOT" >&2
echo "[entrypoint] MCP OAuth state: work=$VINC_MCP_STATE_DIR snapshot=$VINC_MCP_STATE_SNAPSHOT"
case "$VINC_MCP_STATE_SNAPSHOT" in
  "$PERSIST_ROOT"/*) : ;;
  *) echo "[entrypoint] ⚠ 스냅샷이 영속 볼륨($PERSIST_ROOT) 밖이다 —" \
          "배포마다 커넥터 재인가가 필요해진다." >&2 ;;
esac

EMBED_PORT="${VINC_EMBED_PORT:-8791}"
if [ "${VINC_EMBED:-on}" = "on" ]; then
  if [ -n "${VINC_EMBED_REMOTE:-}" ]; then
    export VINC_EMBED_ENCODE="${VINC_EMBED_REMOTE%/}"
    echo "[entrypoint] 임베딩 모델은 원격이다 — $VINC_EMBED_ENCODE"
  else
    export VINC_EMBED_ENCODE="http://127.0.0.1:${EMBED_PORT}"
  fi
fi

SIDECAR_PIDFILE="${VINC_SIDECAR_PIDFILE:-/tmp/vinc-sidecar.pid}"

exit_reason() {
  case "$1" in
    137) echo "OOM(SIGKILL, 137) — 컨테이너 메모리 한도 초과로 커널이 죽였다" ;;
    139) echo "SIGSEGV(139) — 네이티브 크래시(onnxruntime·확장 의심)" ;;
    143) echo "SIGTERM(143) — 정상 종료 신호" ;;
    *)   echo "종료코드 $1" ;;
  esac
}

start_sidecar() {
  rm -f "$SIDECAR_PIDFILE"
  (
    if [ -n "$STORE_IS_DATABASE" ]; then
      python -m api.cli serve --host 127.0.0.1 --port 8787 --token="$VINC_SIDECAR_TOKEN" &
    else
      python -m api.cli serve --host 127.0.0.1 --port 8787 \
        --token="$VINC_SIDECAR_TOKEN" --data "$DATA_DIR" &
    fi
    spid=$!
    echo "$spid" > "$SIDECAR_PIDFILE"
    src=0
    wait "$spid" || src=$?
    echo "[entrypoint] sidecar(pid=$spid) 종료: $(exit_reason "$src")" >&2
  ) &
  sc_wait=0
  while [ ! -s "$SIDECAR_PIDFILE" ] && [ "$sc_wait" -lt 100 ]; do
    sc_wait=$((sc_wait + 1))
    sleep 0.05
  done
}

sidecar_healthy() {
  curl -sf --max-time "${VINC_HEALTH_CURL_MAX_S:-10}" "http://127.0.0.1:8787/health?live=1" 2>/dev/null \
    | grep -q '"status":[[:space:]]*"ok"'
}

wait_for_sidecar_health() {
  i=0
  while [ "$i" -lt "$1" ]; do
    if sidecar_healthy; then
      return 0
    fi
    i=$((i + 1))
    sleep 1
  done
  return 1
}

MCP_ARGS="--host 0.0.0.0 --port 8790 --base http://127.0.0.1:8787 --token=$VINC_SIDECAR_TOKEN --no-spawn"
if [ -n "$VINC_MCP_TOKEN" ]; then
  MCP_ARGS="$MCP_ARGS --auth-token=$VINC_MCP_TOKEN"
fi
if [ -n "$VINC_MCP_ISSUER" ]; then
  MCP_ARGS="$MCP_ARGS --oauth --issuer $VINC_MCP_ISSUER"
fi

shutdown() {
  trap '' TERM INT
  echo "[entrypoint] shutdown start" >&2
  kill "$(cat "$MIRROR_PIDFILE" 2>/dev/null)" 2>/dev/null || true
  kill "$MIRROR_SUP_PID" 2>/dev/null || true
  kill "$WATCHDOG_PID" 2>/dev/null || true
  kill "$EMBED_SUP_PID" 2>/dev/null || true
  kill "$(cat "$EMBED_PIDFILE" 2>/dev/null)" 2>/dev/null || true
  kill "$MCP_PID" 2>/dev/null || true
  sc=$(cat "$SIDECAR_PIDFILE" 2>/dev/null)
  if [ -n "$sc" ]; then
    kill "$sc" 2>/dev/null || true
    i=0
    while [ "$i" -lt "${VINC_SIDECAR_STOP_WAIT_S:-40}" ] && kill -0 "$sc" 2>/dev/null; do
      i=$((i + 1))
      sleep 1
    done
    if kill -0 "$sc" 2>/dev/null; then
      echo "[entrypoint] ⚠ 사이드카가 ${VINC_SIDECAR_STOP_WAIT_S:-40}초 안에 닫히지 않았다 — WAL 이 미완결로" \
           "남을 수 있다(다음 기동에서 최근 쓰기 유실)" >&2
    else
      echo "[entrypoint] 사이드카 정상 종료 — 스토어 close 완료(${i}s)"
    fi
  fi
  rel=$(timeout 5 python -m store.handoff status 2>/dev/null || echo "unknown")
  echo "[entrypoint] shutdown end — writer release: ${rel:-unknown}" >&2
  exit 0
}

# shellcheck disable=SC2086
VINC_MCP_HOLD=1 python -m api.cli mcp serve-http $MCP_ARGS &
MCP_PID=$!
trap shutdown TERM INT
hrc=0
python -m store.handoff wait || hrc=$?
if [ "$hrc" = "3" ]; then
  echo "[entrypoint] 낡은 리비전 — 스토어를 열지 않고 종료를 기다린다" >&2
  wait "$MCP_PID" || true
  exit 0
elif [ "$hrc" = "4" ]; then
  echo "[entrypoint] ✗ 이전 writer 가 넘기지 않았다 — 스토어를 열지 않고 종료한다(배포 실패)." \
       "의도한 넘겨받기면 hub-deploy 를 handoff_takeover=<이전 리비전> 으로 손으로 불러" \
       "VINC_HANDOFF_TAKEOVER 를 이 배포에만 싣는다." >&2
  kill "$MCP_PID" 2>/dev/null || true
  wait "$MCP_PID" 2>/dev/null || true
  exit 1
elif [ "$hrc" != "0" ]; then
  echo "[entrypoint] ✗ writer 인계 판정 실패(rc=$hrc) — 스토어를 열지 않고 종료한다" >&2
  kill "$MCP_PID" 2>/dev/null || true
  wait "$MCP_PID" 2>/dev/null || true
  exit 1
fi

rc=0
python -m api.cli migrate-dim --data "$DATA_DIR" || rc=$?
if [ "$rc" = "3" ]; then
  echo "[entrypoint] ⚠ 벡터 차원 재구축 실패 — 옛 스토어로 기동한다. 벡터를 지키기 위해" \
       "임베딩 워커를 끈다(VINC_EMBED=off). 이 리비전은 텍스트 팔로만 답한다." >&2
  export VINC_EMBED=off
elif [ "$rc" != "0" ]; then
  echo "[entrypoint] 기동 중단 — migrate-dim rc=$rc" >&2
  exit 1
fi

start_sidecar


SIDECAR_BOOT_TIMEOUT="${VINC_SIDECAR_BOOT_TIMEOUT:-300}"
SIDECAR_HEALTH_TRIES="${VINC_SIDECAR_HEALTH_TRIES:-30}"
echo "[entrypoint] waiting for sidecar health (최대 ${SIDECAR_BOOT_TIMEOUT}s — WAL 재생 여유)..."
boot_waited=0
while [ "$boot_waited" -lt "$SIDECAR_BOOT_TIMEOUT" ]; do
  if wait_for_sidecar_health "$SIDECAR_HEALTH_TRIES"; then
    echo "[entrypoint] sidecar ready (${boot_waited}s 대기)"
    break
  fi
  boot_waited=$((boot_waited + SIDECAR_HEALTH_TRIES))
  if ! kill -0 "$(cat "$SIDECAR_PIDFILE" 2>/dev/null)" 2>/dev/null; then
    echo "[entrypoint] sidecar 프로세스가 사라졌다 — 대기 중단(${boot_waited}s)" >&2
    exit 1
  fi
  echo "[entrypoint] … 아직 뜨지 않음(${boot_waited}s/${SIDECAR_BOOT_TIMEOUT}s) — 프로세스는 살아 있다"
done
if [ "$boot_waited" -ge "$SIDECAR_BOOT_TIMEOUT" ]; then
  echo "[entrypoint] sidecar health check timed out (${SIDECAR_BOOT_TIMEOUT}s)" >&2
  exit 1
fi

MIRROR_PIDFILE="${VINC_NODE_MIRROR_PIDFILE:-/tmp/vinc-node-mirror.pid}"
MIRROR_SUP_PID=""
if [ "${VINC_NODE_MIRROR_REBUILD:-on}" = "on" ]; then
  (
    echo "[entrypoint] node-mirror: start — 배포마다 한 번, 배경으로 돈다"
    t0=$(date +%s)
    if [ -n "${VINC_EMBED_REMOTE:-}" ]; then
      mine=$(python3 -c 'from store.encoder_runtime import fingerprint; print(fingerprint())')
      build=${VINC_ENCODER_BUILD:-}
      ready=0
      for i in $(seq 1 60); do
        remote=$(curl -fsS --max-time 5 "${VINC_EMBED_REMOTE%/}/health" 2>/dev/null \
          | python3 -c 'import json,sys; d=json.load(sys.stdin) or {}; print((d.get("encoder_runtime") or "") + " " + (d.get("encoder_build") or ""))' \
            2>/dev/null || true)
        if [ -n "$mine" ] && [ -n "$build" ] && [ "$remote" = "$mine $build" ]; then
          ready=1
          break
        fi
        sleep 10
      done
      if [ "$ready" != 1 ]; then
        echo "[entrypoint] node-mirror: FAILED after $(( $(date +%s) - t0 ))s" \
             "— encoder runtime/build did not match this hub" >&2
        exit 0
      fi
    fi
    snap_wait=${VINC_NODE_MIRROR_AFTER_SNAPSHOT_S:-900}
    waited=0
    while [ "$waited" -lt "$snap_wait" ]; do
      snap=$(curl -fsS --max-time 5 -H "Authorization: Bearer ${VINC_SIDECAR_TOKEN}" "http://127.0.0.1:8787/health?live=1" 2>/dev/null \
        | python3 -c 'import json,sys; s=(json.load(sys.stdin) or {}).get("snapshot"); print("go" if not isinstance(s, dict) or s.get("state") == "off" or s.get("age_s") is not None else "wait")' \
          2>/dev/null || echo wait)
      [ "$snap" = "go" ] && break
      sleep 15
      waited=$((waited + 15))
    done
    echo "[entrypoint] node-mirror: first snapshot gate passed after ${waited}s (cap ${snap_wait}s)"
    curl -sS -m "${VINC_NODE_MIRROR_MAX_S:-14400}" -X POST \
      -H "Authorization: Bearer $VINC_SIDECAR_TOKEN" \
      -H "Content-Type: application/json" -d '{}' \
      -o "$MIRROR_PIDFILE.out" -w '%{http_code}' \
      http://127.0.0.1:8787/node-mirror/rebuild > "$MIRROR_PIDFILE.code" 2>&1 &
    cpid=$!
    echo "$cpid" > "$MIRROR_PIDFILE"
    rc=0
    wait "$cpid" || rc=$?
    out=$(python3 - "$MIRROR_PIDFILE.out" <<'PYEOF' 2>/dev/null || echo "(unreadable response)"
import json, sys
path = sys.argv[1]
try:
    raw = open(path, encoding="utf-8", errors="replace").read()
except OSError:
    print("(no response body)"); sys.exit(0)
try:
    d = json.loads(raw)
except ValueError:
    print(" ".join(raw.split())); sys.exit(0)
if isinstance(d, dict):
    for k in ("owners", "id_collisions"):
        if isinstance(d.get(k), list):
            d[k] = len(d[k])
print(json.dumps(d, ensure_ascii=False, separators=(",", ":")))
PYEOF
)
    code=$(tr -dc '0-9' < "$MIRROR_PIDFILE.code" 2>/dev/null)
    if [ "$rc" = "0" ] && [ "$code" = "200" ]; then
      echo "[entrypoint] node-mirror: done in $(( $(date +%s) - t0 ))s — $out"
    else
      echo "[entrypoint] node-mirror: FAILED after $(( $(date +%s) - t0 ))s" \
           "(rc=$rc http=${code:-?}) — $out" >&2
    fi
  ) &
  MIRROR_SUP_PID=$!
fi

EMBED_PIDFILE="${VINC_EMBED_PIDFILE:-/tmp/vinc-embed.pid}"
EMBED_STATE_FILE="${VINC_EMBED_STATE_FILE:-/tmp/vinc-embed-state.json}"
export VINC_EMBED_STATE_FILE="$EMBED_STATE_FILE"
EMBED_SUP_PID=""
write_embed_state() {
  local tmp="${EMBED_STATE_FILE}.tmp.$$"
  printf '%s\n' "$1" > "$tmp" && mv -f "$tmp" "$EMBED_STATE_FILE"
}
if [ "${VINC_EMBED:-on}" = "on" ]; then
  (
    attempt=0
    while true; do
      if [ -n "${VINC_EMBED_REMOTE:-}" ]; then
        w_port=0; w_where="remote:${VINC_EMBED_REMOTE}"
      else
        w_port="$EMBED_PORT"; w_where="127.0.0.1:$EMBED_PORT"
      fi
      VINC_SIDECAR="http://127.0.0.1:8787" \
        nice -n "${VINC_EMBED_NICE:-5}" sh -c \
          '{ echo 1000 > /proc/self/oom_score_adj; } 2>/dev/null || true; exec python -m vinc_rag.embed.worker "$@"' \
          embed-worker --interval "${VINC_EMBED_INTERVAL:-300}" --encode-port "$w_port" &
      cpid=$!
      wstart=$(date +%s)
      echo "$cpid" > "$EMBED_PIDFILE"
      write_embed_state "{\"state\":\"running\",\"attempt\":$((attempt + 1))}"
      echo "[entrypoint] embed worker started (pid=$cpid, interval=${VINC_EMBED_INTERVAL:-300}s," \
           "encode=$w_where, attempt=$((attempt + 1)))"
      rc=0
      wait "$cpid" || rc=$?
      if [ $(( $(date +%s) - wstart )) -ge "${VINC_EMBED_STABLE_S:-600}" ]; then
        attempt=0
      fi
      attempt=$((attempt + 1))
      case "$rc" in
        0) why="종료코드 0(루프가 스스로 끝났다 — 상주 모드에서는 비정상)" ;;
        *) why=$(exit_reason "$rc") ;;
      esac
      echo "[entrypoint] ⚠ embed worker 종료: $why" >&2
      if [ "$rc" = "143" ]; then
        exit 0
      fi
      if [ "$attempt" -ge "${VINC_EMBED_MAX_RESTARTS:-3}" ]; then
        write_embed_state "{\"state\":\"gave_up\",\"attempts\":$attempt,\"last_exit\":$rc}"
        echo "[entrypoint] ⚠ embed worker 재기동 상한($attempt) 도달 — 감시 중단." \
             "벡터 검색은 꺼진 채로 남고 /health 의 embed.pending 이 줄지 않는다." >&2
        exit 1
      fi
      sleep "${VINC_EMBED_RESTART_BACKOFF:-120}"
    done
  ) &
  EMBED_SUP_PID=$!
fi

SIDECAR_STABLE_S="${VINC_SIDECAR_STABLE_S:-300}"
SIDECAR_MAX_RESTARTS="${VINC_SIDECAR_MAX_RESTARTS:-5}"
SIDECAR_HUNG_S="${VINC_SIDECAR_HUNG_S:-120}"
SIDECAR_POLL_S="${VINC_SIDECAR_POLL_S:-5}"
SIDECAR_KILL_PAUSE_S="${VINC_SIDECAR_KILL_PAUSE_S:-2}"
MAIN_PID=$$

give_up_and_recycle() {
  echo "[entrypoint] ⚠ $1 — 컨테이너를 내린다. 이 안에서 다시 여는 것으로는 못 고치는" \
       "상태이고(작업본이 로컬이라 복원이 안 걸린다), 새 레플리카만 스냅샷에서 복원한다." >&2
  kill -TERM "$MAIN_PID" 2>/dev/null || true
}
(
  restart_count=0
  restart_at=0
  last_ok="$(date +%s)"
  while true; do
    sleep "$SIDECAR_POLL_S"
    now="$(date +%s)"
    pid="$(cat "$SIDECAR_PIDFILE" 2>/dev/null || true)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      if sidecar_healthy; then
        last_ok="$now"
        if [ "$restart_count" -gt 0 ] && [ "$restart_at" -gt 0 ] \
           && [ "$(( now - restart_at ))" -ge "$SIDECAR_STABLE_S" ]; then
          echo "[entrypoint] sidecar 안정(${SIDECAR_STABLE_S}s) — 재기동 카운터 초기화"
          restart_count=0
          restart_at=0
        fi
      elif [ "$(( now - last_ok ))" -ge "$SIDECAR_HUNG_S" ]; then
        give_up_and_recycle "sidecar 가 살아 있는데 ${SIDECAR_HUNG_S}s 무응답이다(멈춤)"
        exit 1
      fi
      continue
    fi
    restart_count=$((restart_count + 1))
    if [ "$restart_count" -gt "$SIDECAR_MAX_RESTARTS" ]; then
      give_up_and_recycle "sidecar 재기동 ${SIDECAR_MAX_RESTARTS}회 연속 실패"
      exit 1
    fi
    echo "[entrypoint] ⚠ sidecar(pid=${pid:-?}) 무응답 —" \
         "재기동 시도 $restart_count/$SIDECAR_MAX_RESTARTS" >&2
    sleep "$SIDECAR_KILL_PAUSE_S"
    start_sidecar
    restart_at="$(date +%s)"
    if wait_for_sidecar_health "$SIDECAR_HEALTH_TRIES"; then
      last_ok="$(date +%s)"
      echo "[entrypoint] sidecar 재기동 후 헬스 통과(pid=$(cat "$SIDECAR_PIDFILE" 2>/dev/null))" \
           "— ${SIDECAR_STABLE_S}s 유지되면 회복으로 친다"
    else
      echo "[entrypoint] ⚠ sidecar 재기동 후에도 헬스 실패(pid=$(cat "$SIDECAR_PIDFILE" 2>/dev/null))" >&2
    fi
  done
) &
WATCHDOG_PID=$!


wait "$MCP_PID"
rc=$?
echo "[entrypoint] MCP 종료(rc=$rc) — 사이드카 정리" >&2
shutdown_rc=$rc
kill "$WATCHDOG_PID" 2>/dev/null || true
kill "$(cat "$SIDECAR_PIDFILE" 2>/dev/null)" 2>/dev/null || true
exit "$shutdown_rc"
