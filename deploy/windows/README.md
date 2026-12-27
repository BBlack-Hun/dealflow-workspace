# 윈도우 PC 배포 (Docker Desktop + Tailscale Funnel)

사무실 윈도우 PC 한 대에서 운영한다. OCI 배포(`deploy/README.md`)와 같은 이미지,
같은 `docker-compose.prod.yml` 을 쓰고 `docker-compose.windows.yml` 만 덧붙인다.

```
브라우저 · 다른 PC 의 발송기
   │ https://<기기이름>.<tailnet>.ts.net        ← Tailscale Funnel 이 https 를 끝낸다
   ▼
이 PC 127.0.0.1:8080 ── Caddy(http · 기록 · 보안 헤더) ── web:8000
   ▲                                                      │
같은 PC 의 발송기 (http://127.0.0.1:8080)          도커 볼륨 dealflow_data (DB)
```

공유기 포트를 열지 않고 인증서도 받지 않는다. 주소는 Tailscale 기기 이름이 정한다.

명령은 모두 **Git Bash** 에서 저장소 뿌리(`C:\dealflow\app`)를 기준으로 친다.
`DC` 는 아래 줄임이다.

```bash
DC="docker compose -f deploy/docker-compose.prod.yml -f deploy/docker-compose.windows.yml"
```

---

## 1. PC 준비 (한 번)

| 할 일 | 왜 |
|---|---|
| 전원 › 절전 `안 함`, 바이오스 `정전 뒤 자동 켜짐` | 꺼지면 앱 · 자동 발송이 같이 멈춘다 |
| 윈도우 자동 로그인 | Docker Desktop 은 로그인해야 뜬다 |
| 윈도우 업데이트 `사용 시간` 을 낮으로 | 발송 시간(09~19시)에 재부팅되지 않게 |
| `wsl --install` 뒤 재부팅 | Docker Desktop 의 엔진 |
| Docker Desktop — `WSL 2 엔진`, `로그인하면 시작` | 재부팅 뒤 컨테이너가 저절로 돌아온다(`restart: unless-stopped`) |
| Git for Windows | 코드 받기 · 이 폴더의 스크립트(Git Bash) |
| Tailscale — 관리용 맥과 같은 계정, `Run unattended` | 바깥 주소(Funnel) · 원격 관리 |
| 선택 기능 `OpenSSH 서버` 켜기 — `sshd_config` 에 `PasswordAuthentication no`, 방화벽 규칙의 원격 주소는 `100.64.0.0/10`(Tailscale)만 | 맥에서 배포하러 들어오는 문. 기본값은 사무실 LAN 전체에 비밀번호 로그인을 받는다 |
| ssh 로 들어와 `docker pull python:3.12-slim` 시험 — `error getting credentials` 가 나면 `%UserProfile%\.docker\config.json` 의 `credsStore` 줄을 지운다 | ssh 세션에서는 Docker Desktop 의 자격 증명 도우미가 안 돌아 빌드가 깨질 수 있다 |
| `%UserProfile%\.wslconfig` 에 `[wsl2]` `memory=4GB` | 도커가 PC 메모리를 다 먹지 않게 |

## 2. 코드와 설정

```bash
# autocrlf 를 꺼서 받는다 — 줄바꿈이 바뀌면 컨테이너 안에서 스크립트가 깨진다.
git clone -c core.autocrlf=false https://github.com/<소유자>/<저장소>.git /c/dealflow/app
```

`deploy/.env` 는 옛 서버 것을 그대로 옮기고(`scp`), **`DEALFLOW_DOMAIN` 만** 새 주소
(`<기기이름>.<tailnet>.ts.net`)로 고친다. 8080 을 다른 프로그램이 쓰면
`DEALFLOW_PORT=<다른 번호>` 를 적는다.

## 3. 데이터 옮기기

**옛 서버를 먼저 멈춘다.** 멈추지 않고 뜬 스냅숏은 그 뒤에 쓰인 것을 잃고, 두 서버가
같이 떠 있으면 예약 발송 · 메일 확인이 양쪽에서 돈다.

```bash
# 옛 서버에서 — 바깥 접속을 끊고, 마지막 스냅숏을 뜨고, 앱을 멈춘다
docker stop deploy-caddy-1
docker exec -w /app deploy-web-1 python scripts/db_snapshot.py \
    /app/data/dealflow.db /app/data/snapshot-final.db      # 행수 · 스키마 버전을 적어 둔다
docker stop deploy-web-1
```

```bash
# 이 PC 에서 — 스냅숏을 C:\dealflow\in 에 받아 둔 뒤.
# 미리 띄워 본 적이 있으면 볼륨부터 새로 만든다: 옛 -wal 이 남아 있으면 새 DB 에 섞인다.
$DC down
docker volume rm dealflow_data
docker volume create dealflow_data
MSYS_NO_PATHCONV=1 docker run --rm -v dealflow_data:/d -v C:/dealflow/in:/in:ro alpine \
  sh -c 'rm -f /d/dealflow.db-wal /d/dealflow.db-shm && cp /in/<스냅숏>.db /d/dealflow.db'
```

볼륨은 `external` 이라 `docker compose down -v` 로는 지워지지 않는다. Docker Desktop 의
`Clean / Purge data` · `Reset to factory defaults` 는 **지운다** — 누르지 않는다.

> **운영 DB 사본으로 미리 띄워 볼 때**: 예약 발송 · 자동화 · 메일 확인이 사본에서도
> 돈다. 발송기를 붙이지 말고, `.env` 에서 `DEALFLOW_SMTP_*` 를 빼고, Funnel 을 켜지
> 않은 채 짧게 보고 내린다. 옛 서버를 멈추기 전에는 운영 설정 그대로 오래 두지 않는다.

## 4. 올리기

```bash
$DC build
# 띄우기 전에 견준다 — 뜬 뒤에는 마이그레이션 · 예약 실이 숫자를 바꿀 수 있다.
MSYS_NO_PATHCONV=1 $DC run --rm --no-deps --entrypoint python web \
  scripts/db_snapshot.py --verify data/dealflow.db
$DC up -d
curl -fsS http://127.0.0.1:8080/health
```

행수 합계와 스키마 버전이 옛 서버에서 스냅숏을 뜰 때 나온 값과 같아야 한다.

## 5. 바깥 주소 (Funnel)

```bash
tailscale funnel --bg 8080      # https://<기기이름>.<tailnet>.ts.net → 127.0.0.1:8080
tailscale funnel status
```

기기 이름은 Tailscale 관리 화면에서 정한다. 주소를 바꾸면 고칠 곳은 넷이다:
`deploy/.env` 의 `DEALFLOW_DOMAIN`, 각 발송기의 `server_url`, 팀원 즐겨찾기,
맥의 배포 스크립트가 확인하는 주소.

## 6. 발송기

`agent/config.yaml` 의 `server_url`:

- 이 PC 의 발송기 → `http://127.0.0.1:8080` (인터넷이 끊겨도 붙는다)
- 다른 PC 의 발송기 → `https://<기기이름>.<tailnet>.ts.net`

## 7. 배포

맥에서 Tailscale 을 거쳐 ssh 로 부른다. 받기 → 배포 전 백업 → 다시 띄우기 →
헬스체크 → 실패하면 되돌리기까지 한다.

```bash
ssh <계정>@<기기이름> '"C:\Program Files\Git\bin\bash.exe" /c/dealflow/app/deploy/windows/deploy.sh'
```

GitHub Actions 의 `deploy` 는 밖에서 이 PC 로 들어올 길이 없어 쓰지 않는다
(`gh workflow disable deploy`). 테스트 뒤에만 배포하던 관문도 같이 없어지므로,
**`tests` 가 초록인 것을 보고** 부른다.

- **되돌리기는 코드만 되돌린다.** 새 버전이 DB 판을 올린 뒤 실패했다면 옛 코드도 뜨지
  못한다. 그때는 스크립트가 알려 준 `predeploy-<시각>.db` 를 3장의 `cp` 명령으로
  `dealflow.db` 자리에 넣고(`$DC stop web` 뒤, `-wal` · `-shm` 을 지우고) 다시 올린다.
- **Caddyfile 을 고친 배포** 뒤에는 caddy 를 따로 다시 만든다 — `deploy/README.md` 의
  「Caddyfile 을 바꿨을 때」와 같고, 명령의 `docker compose -f …` 자리에 `$DC` 를 쓴다.

## 8. 백업

앱이 매일 `daily-<날짜>.db` 를 볼륨 안에 뜬다(7일 보관, `deploy/README.md` 8장).
PC 가 죽으면 볼륨도 같이 가므로 하루 한 번 NAS 로 내보낸다.

```bat
schtasks /Create /TN dealflow-nas-backup /SC DAILY /ST 12:00 /TR "\"C:\Program Files\Git\bin\bash.exe\" -c \"/c/dealflow/app/deploy/windows/backup.sh //<NAS>/<공유폴더>/dealflow >> /c/dealflow/backup.log 2>&1\""
```

`backup.sh` 는 가장 최근 일일 백업이 48시간 안의 것이고 무결성 검사를 통과할 때만
gzip 으로 넣는다. 실패하면 0 이 아닌 값으로 끝나 작업 스케줄러 기록에 남고, 까닭은
`C:\dealflow\backup.log` 에 남는다. 알림은 없다 — NAS 의 최신 파일 날짜를 가끔 본다.

## 9. 다른 PC 에서 되살리기

1~2장을 새 PC 에서 하고, NAS 의 가장 최근 `daily-*.db.gz` 를 풀어 3장의 명령으로
넣은 뒤 4~5장을 한다. 새 PC 의 Tailscale 기기 이름을 옛 PC 와 같게 주면(옛 기기는
관리 화면에서 지운다) 주소가 그대로라 발송기 · 즐겨찾기를 고칠 것이 없다.
