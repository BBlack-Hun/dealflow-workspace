#!/bin/bash
# 가장 최근 일일 백업 하나를 검사해서 gzip 으로 NAS 폴더에 넣는다. 윈도우 작업
# 스케줄러가 매일 부른다(deploy/windows/README.md). OCI 때는 NAS 가 받아 갔지만,
# 사무실 PC 는 밖에서 들어올 길이 없어 PC 가 밀어 넣는다.
#
#   "C:\Program Files\Git\bin\bash.exe" deploy/windows/backup.sh //NAS이름/공유폴더/dealflow
#
# shortcut: NAS 쪽 옛 파일은 지우지 않는다(하루 약 6MB), 용량이 문제 되면 보관 기간을 넣는다.
set -euo pipefail
export MSYS_NO_PATHCONV=1
DEST=${1:?백업을 넣을 폴더를 주세요}
cd "$(dirname "$0")/../.."
DC="docker compose -f deploy/docker-compose.prod.yml -f deploy/docker-compose.windows.yml"

# 이틀 넘게 새 백업이 없으면 앱의 일일 백업이 멈춘 것 — 옛 파일을 새것처럼 보내지 않는다.
f=$($DC exec -T web python -c '
import glob, os, sqlite3, sys, time
fs = sorted(glob.glob("data/daily-*.db"), key=os.path.getmtime)
if not fs:
    sys.exit("일일 백업 파일이 없습니다")
f = fs[-1]
if time.time() - os.path.getmtime(f) > 48 * 3600:
    sys.exit("최근 일일 백업이 48시간보다 오래됨: " + f)
r = sqlite3.connect("file:%s?mode=ro" % f, uri=True).execute("pragma integrity_check").fetchone()[0]
if r != "ok":
    sys.exit("무결성 검사 실패: " + r)
print(os.path.basename(f))
' | tr -d '\r')

# 다 쓴 뒤에 이름을 바꾼다 — 끊긴 복사가 온전한 백업처럼 남지 않게.
$DC exec -T web gzip -c "data/$f" > "$DEST/$f.gz.part"
gzip -t "$DEST/$f.gz.part"
mv -f "$DEST/$f.gz.part" "$DEST/$f.gz"
echo "$(date +%FT%T) $f.gz"
