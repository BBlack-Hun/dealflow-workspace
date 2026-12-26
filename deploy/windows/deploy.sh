#!/bin/bash
# 윈도우 PC 배포 — Git Bash 로 돈다(맥에서 Tailscale 을 거쳐 ssh 로 부른다).
#
#   "C:\Program Files\Git\bin\bash.exe" deploy/windows/deploy.sh
#
# 절차는 deploy/deploy.sh(OCI)와 같다: 받기 → 배포 전 백업 → 다시 띄우기 → 헬스체크 →
# 실패하면 되돌리기. 다른 점은 데이터가 도커 볼륨에 있어 백업 정리도 컨테이너 안에서
# 한다는 것 하나다.
set -euo pipefail
# Git Bash 는 `/app/...` 같은 인자를 윈도우 경로로 바꿔서 docker 에 넘긴다 — 끈다.
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/../.."
DC="docker compose -f deploy/docker-compose.prod.yml -f deploy/docker-compose.windows.yml"

PREV=$(git rev-parse HEAD)
echo "지금 버전: ${PREV:0:8}"

# 바뀐 것이 없으면 백업도 뜨지 않는다 — 다시 누를 때마다 DB 사본이 쌓이지 않게.
git fetch --quiet origin main
NEW=$(git rev-parse origin/main)
if [ "$PREV" = "$NEW" ]; then
  echo "이미 최신입니다 — 할 일 없음"
  exit 0
fi

# 마이그레이션이 데이터를 건드린다. 되돌릴 수 있게 바꾸기 직전에 뜬다.
STAMP=$(date +%Y%m%d-%H%M%S)
$DC exec -T web python scripts/db_snapshot.py data/dealflow.db "data/predeploy-$STAMP.db" >/dev/null
$DC exec -T web rm -f "data/predeploy-$STAMP.db-wal" "data/predeploy-$STAMP.db-shm"
echo "배포 전 백업: predeploy-$STAMP.db"

git reset --hard --quiet "$NEW"
echo "새 버전: ${NEW:0:8}"
$DC up -d --build 2>&1 | tail -5

# 떴는지 실제로 확인한다. 컨테이너가 올라온 것과 앱이 답하는 것은 다르다.
HEALTH="http://$($DC port caddy 80)/health"
for i in $(seq 1 30); do
  if curl -fsS -m 5 "$HEALTH" >/dev/null 2>&1; then
    echo "배포 성공: ${NEW:0:8}"
    # 2주 지난 배포 전 백업은 곁딸린 -wal·-shm 과 같이 지운다.
    $DC exec -T web find data -maxdepth 1 -name "predeploy-*.db*" -mtime +14 -delete
    exit 0
  fi
  sleep 3
done

# 안 뜨면 되돌린다. 사람이 없을 때 배포가 나가도 화면은 살아 있어야 한다.
echo "헬스체크 실패 — ${PREV:0:8} 로 되돌립니다"
git reset --hard --quiet "$PREV"
$DC up -d --build 2>&1 | tail -3
echo "되돌렸습니다. 데이터 백업: predeploy-$STAMP.db"
exit 1
