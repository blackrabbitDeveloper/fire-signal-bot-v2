# GF2 전략 디스코드 알림봇

매월 마지막 금요일 KST 22시에 GitHub Actions로 자동 실행되는 GF2 전략 리밸런싱 알림봇.

## 설정

### 1. GitHub Secrets 설정
- `DISCORD_WEBHOOK_URL`: 디스코드 웹훅 URL

### 2. 총 자산 설정
`.github/workflows/monthly.yml`의 `TOTAL_ASSET` 환경변수 수정 (기본값: 5000만원)

### 3. 디스코드 웹훅 생성
디스코드 채널 → 설정 → 연동 → 웹후크 → 새 웹후크 → URL 복사 → GitHub Secrets에 등록

## 실행

### 자동 실행
매주 금요일 UTC 13:00 (KST 22:00)에 실행되며, 마지막 금요일인 경우에만 알림 전송.

### 수동 실행
GitHub Actions → GF2 Monthly Rebalancing Alert → Run workflow

### 로컬 테스트
```bash
pip install -r requirements.txt
python gf2_bot.py  # DISCORD_WEBHOOK_URL 없으면 미리보기 출력
```

## 전략 로직
1. QQQ 21일 실현변동성 계산 (일간수익률 표준편차 × √252)
2. TQQQ 비중 = 15% ÷ (변동성 × 3), 범위 10~60%
3. XLU 15% 고정, GLD = 나머지
4. QQQ < 10개월 SMA이면 TQQQ+XLU → DBMF 전환
