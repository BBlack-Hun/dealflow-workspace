#!/bin/bash
# 윈도우 PC 배포 — Git Bash 로 돈다(맥에서 Tailscale 을 거쳐 ssh 로 부른다).
#
#   "C:\Program Files\Git\bin\bash.exe" deploy/windows/deploy.sh
#
# 절차는 deploy/deploy.sh(OCI)와 같다: 받기 → 배포 전 백업 → 다시 띄우기 → 헬스체크 →
# 실패하면 되돌리기. 다른 점은 데이터가 도커 볼륨에 있어 백업 정리도 컨테이너 안에서
# 한다는 것, 그리고 빌드와 띄우기를 나눠 어느 쪽이 실패해도 되돌리기까지 간다는 것이다.
set -euo pipefail
# Git Bash 는 `/app/...` 같은 인자를 윈도우 경로로 바꿔서 docker 에 넘긴다 — 끈다.
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/../.."
DC="docker compose -f deploy/docker-compose.prod.yml -f deploy/docker-compose.windows.yml"

wait_health() {
  for _ in $(seq 1 30); do
    curl -fsS -m 5 "$HEALTH" >/dev/null 2>&1 && return 0
    sleep 3
  done
  return 1
}

# 함수로 감싼다 — git reset 이 이 파일을 바꿔도 이미 읽은 본문으로 끝까지 돈다.
main() {
  PREV=$(git rev-parse HEAD)
  echo "지금 버전: ${PREV:0:8}"

  # 바뀐 것이 없으면 백업도 뜨지 않는다 — 다시 누를 때마다 DB 사본이 쌓이지 않게.
  git fetch --quiet origin main
  NEW=$(git rev-parse origin/main)
  if [ "$PREV" = "$NEW" ]; then
    echo "이미 최신입니다 — 할 일 없음"
    exit 0
  fi

  # 주소는 바꾸기 전에 구한다 — 새 버전이 안 뜬 뒤에는 물어볼 곳이 없을 수 있다.
  HEALTH="http://$($DC port caddy 80 | tr -d '\r')/health"

  # 마이그레이션이 데이터를 건드린다. 되돌릴 수 있게 바꾸기 직전에 뜬다.
  STAMP=$(date +%Y%m%d-%H%M%S)
  $DC exec -T web python scripts/db_snapshot.py data/dealflow.db "data/predeploy-$STAMP.db" >/dev/null
  $DC exec -T web rm -f "data/predeploy-$STAMP.db-wal" "data/predeploy-$STAMP.db-shm"
  echo "배포 전 백업: predeploy-$STAMP.db"

  git reset --hard --quiet "$NEW"
  echo "새 버전: ${NEW:0:8}"

  # 빌드가 깨지면 옛 컨테이너는 그대로 돌고 있다 — 코드만 되돌리면 끝이다.
  # (되돌리지 않으면 다음 실행이 "이미 최신"이라며 아무것도 하지 않는다.)
  if ! $DC build 2>&1 | tail -5; then
    git reset --hard --quiet "$PREV"
    echo "빌드 실패 — ${PREV:0:8} 가 그대로 돌고 있습니다"
    exit 1
  fi

  # 새 web 이 안 뜨면 up 이 0 이 아닌 값으로 끝난다. 판정은 아래 헬스체크가 한다.
  $DC up -d 2>&1 | tail -5 || true

  # 떴는지 실제로 확인한다. 컨테이너가 올라온 것과 앱이 답하는 것은 다르다.
  if wait_health; then
    echo "배포 성공: ${NEW:0:8}"
    # 2주 지난 배포 전 백업은 곁딸린 -wal·-shm 과 같이 지운다.
    $DC exec -T web find data -maxdepth 1 -name "predeploy-*.db*" -mtime +14 -delete
    exit 0
  fi

  # 안 뜨면 되돌린다. 사람이 없을 때 배포가 나가도 화면은 살아 있어야 한다.
  echo "헬스체크 실패 — ${PREV:0:8} 로 되돌립니다"
  git reset --hard --quiet "$PREV"
  $DC up -d --build 2>&1 | tail -3 || true
  if wait_health; then
    echo "되돌렸습니다. 데이터 백업: predeploy-$STAMP.db"
  else
    # 코드만 되돌린다 — 새 버전이 DB 판을 올렸다면 옛 코드는 그 판을 몰라 뜨지 못한다.
    echo "되돌린 버전도 뜨지 않습니다 — predeploy-$STAMP.db 로 DB 를 되돌려야 합니다(README 7장)"
  fi
  exit 1
}

main "$@"
exit
