"""
GF2 전략 디스코드 알림봇 (GitHub Actions용)
=============================================
매월 마지막 금요일 KST 22시에 자동 실행.
포트폴리오 비중을 계산해서 디스코드 웹훅으로 전송.

환경변수:
  DISCORD_WEBHOOK_URL  디스코드 웹훅 URL
  TOTAL_ASSET          총 자산 (만원, 기본 5000)
  FORCE_RUN            마지막 금요일 체크 스킵 (workflow_dispatch용)
"""

import calendar
import io
import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

# Windows 콘솔 UTF-8 출력 보장
if sys.stdout.encoding != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import numpy as np
import pandas as pd
import requests
import yfinance as yf

# ============================================================
# 설정
# ============================================================

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")
TOTAL_ASSET = float(os.environ.get("TOTAL_ASSET", "5000"))
FORCE_RUN = os.environ.get("FORCE_RUN", "false").lower() == "true"

TARGET_VOL = 0.15
MIN_W = 0.10
MAX_W = 0.60
XLU_PCT = 0.15
SMA_MONTHS = 10

DATA_DIR = Path(__file__).parent / "data"
LAST_RESULT_PATH = DATA_DIR / "last_result.json"

KST = timezone(timedelta(hours=9))

# ============================================================
# 마지막 금요일 체크
# ============================================================


def is_last_friday_of_month() -> bool:
    """오늘(KST)이 이번 달 마지막 금요일인지 확인."""
    today = datetime.now(KST).date()
    if today.weekday() != 4:  # 0=Mon, 4=Fri
        return False
    _, last_day = calendar.monthrange(today.year, today.month)
    # 마지막 금요일 = 이번 금요일 + 7일이 다음 달이면 마지막
    return today.day + 7 > last_day


# ============================================================
# 데이터 계산
# ============================================================


def calculate() -> tuple[dict | None, str | None]:
    """QQQ 데이터를 다운로드하고 GF2 전략 비중을 계산."""
    qqq = yf.download("QQQ", period="1y", auto_adjust=True, progress=False)
    if qqq.empty:
        return None, "QQQ 데이터 조회 실패"

    close = qqq["Close"]
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]

    daily_ret = close.pct_change().dropna()

    # 변동성 (연율화)
    vol_21d = daily_ret.iloc[-21:].std() * np.sqrt(252) * 100
    vol_5d = daily_ret.iloc[-5:].std() * np.sqrt(252) * 100
    vol_63d = (
        daily_ret.iloc[-63:].std() * np.sqrt(252) * 100
        if len(daily_ret) >= 63
        else 0
    )

    # 10개월 SMA
    qqq_monthly = close.resample("ME").last()
    if len(qqq_monthly) >= SMA_MONTHS:
        sma_10m = float(qqq_monthly.iloc[-SMA_MONTHS:].mean())
    else:
        sma_10m = float(close.mean())

    current_price = float(close.iloc[-1])
    is_on = current_price > sma_10m
    sma_dist_pct = (current_price - sma_10m) / sma_10m * 100

    # TQQQ 비중 = 목표변동성 / (실현변동성 × 레버리지)
    rv = vol_21d / 100
    raw_w = TARGET_VOL / (rv * 3) if rv > 0 else 0.40
    tqqq_w = max(MIN_W, min(MAX_W, raw_w))
    tqqq_w = min(tqqq_w, 1.0 - XLU_PCT - 0.10)  # GLD 최소 10%

    # 변동성 수준 라벨
    if vol_21d < 12:
        vol_label, vol_emoji = "매우 평온", "😌"
    elif vol_21d < 18:
        vol_label, vol_emoji = "정상", "🙂"
    elif vol_21d < 25:
        vol_label, vol_emoji = "경계", "😐"
    elif vol_21d < 35:
        vol_label, vol_emoji = "높음", "😰"
    else:
        vol_label, vol_emoji = "극단 공포", "🚨"

    last_date = close.index[-1].strftime("%Y-%m-%d")

    return {
        "date": last_date,
        "price": current_price,
        "sma": sma_10m,
        "sma_dist_pct": sma_dist_pct,
        "is_on": is_on,
        "vol_21d": float(vol_21d),
        "vol_5d": float(vol_5d),
        "vol_63d": float(vol_63d),
        "vol_label": vol_label,
        "vol_emoji": vol_emoji,
        "tqqq_w": float(tqqq_w),
        "raw_w": float(raw_w),
        "xlu_w": XLU_PCT,
    }, None


# ============================================================
# 이전 결과 비교
# ============================================================


def load_last_result() -> dict:
    """이전 실행 결과를 JSON에서 로드."""
    if LAST_RESULT_PATH.exists():
        try:
            data = json.loads(LAST_RESULT_PATH.read_text(encoding="utf-8"))
            if data:
                return data
        except (json.JSONDecodeError, KeyError):
            pass
    return {}


def save_result(data: dict) -> None:
    """현재 결과를 JSON으로 저장."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LAST_RESULT_PATH.write_text(
        json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def build_change_text(current: dict, previous: dict) -> str:
    """전월 대비 비중 변화 텍스트 생성."""
    if not previous or "tqqq_w" not in previous:
        return ""

    prev_on = previous.get("is_on", True)
    curr_on = current["is_on"]

    lines = []

    # 상태 전환
    if prev_on != curr_on:
        if curr_on:
            lines.append("🔄 **Off → On 전환!** DBMF 매도 → TQQQ+XLU 매수")
        else:
            lines.append("🔄 **On → Off 전환!** TQQQ+XLU 매도 → DBMF 매수")
    else:
        # 비중 변화
        tqqq_diff = (current["tqqq_w"] - previous["tqqq_w"]) * 100
        if abs(tqqq_diff) >= 0.5:
            arrow = "🔺" if tqqq_diff > 0 else "🔻"
            lines.append(f"TQQQ {arrow} {tqqq_diff:+.1f}%p")

        prev_gld = 1 - previous["tqqq_w"] - XLU_PCT
        curr_gld = 1 - current["tqqq_w"] - XLU_PCT
        gld_diff = (curr_gld - prev_gld) * 100
        if abs(gld_diff) >= 0.5:
            arrow = "🔺" if gld_diff > 0 else "🔻"
            lines.append(f"GLD  {arrow} {gld_diff:+.1f}%p")

    if not lines:
        lines.append("변동 없음")

    prev_date = previous.get("date", "?")
    return f"전월({prev_date}) 대비:\n" + "\n".join(lines)


# ============================================================
# 디스코드 Embed 생성
# ============================================================


def build_embed(data: dict, change_text: str) -> dict:
    """디스코드 Embed 메시지 생성."""
    sma_dist = data["sma_dist_pct"]

    if data["is_on"]:
        gld_w = 1 - data["tqqq_w"] - XLU_PCT
        color = 0x2ECC71  # 초록
        state = "🟢 ON — 변동성 타겟팅"

        portfolio_text = (
            f"```\n"
            f"TQQQ   {data['tqqq_w']*100:>5.1f}%   {TOTAL_ASSET*data['tqqq_w']:>7,.0f}만원\n"
            f"XLU    {XLU_PCT*100:>5.1f}%   {TOTAL_ASSET*XLU_PCT:>7,.0f}만원\n"
            f"GLD    {gld_w*100:>5.1f}%   {TOTAL_ASSET*gld_w:>7,.0f}만원\n"
            f"─────────────────────────\n"
            f"합계   100.0%   {TOTAL_ASSET:>7,.0f}만원\n"
            f"```"
        )

        formula = f"`TQQQ = 15% ÷ ({data['vol_21d']:.1f}% × 3) = {data['raw_w']*100:.1f}%`"
        if data["raw_w"] > MAX_W:
            formula += f" → 상한 {MAX_W*100:.0f}%"
        elif data["raw_w"] < MIN_W:
            formula += f" → 하한 {MIN_W*100:.0f}%"
    else:
        mf_w = data["tqqq_w"] + XLU_PCT
        gld_w = 1 - mf_w
        color = 0xE74C3C  # 빨강
        state = "🔴 OFF — TQQQ+XLU → DBMF 전환"

        portfolio_text = (
            f"```\n"
            f"TQQQ     0.0%         0만원  ← 보유금지\n"
            f"XLU      0.0%         0만원  ← 보유금지\n"
            f"DBMF   {mf_w*100:>5.1f}%   {TOTAL_ASSET*mf_w:>7,.0f}만원  ← MF전환\n"
            f"GLD    {gld_w*100:>5.1f}%   {TOTAL_ASSET*gld_w:>7,.0f}만원\n"
            f"─────────────────────────────────\n"
            f"합계   100.0%   {TOTAL_ASSET:>7,.0f}만원\n"
            f"```"
        )

        formula = f"`DBMF = {data['tqqq_w']*100:.1f}% + 15% = {mf_w*100:.1f}%`"

    fields = [
        {"name": "상태", "value": state, "inline": False},
        {
            "name": "QQQ 데이터",
            "value": (
                f"종가: **${data['price']:.2f}**\n"
                f"10개월 SMA: ${data['sma']:.2f} ({sma_dist:+.1f}%)\n"
                f"21일 변동성: **{data['vol_21d']:.1f}%** {data['vol_emoji']} {data['vol_label']}\n"
                f"(5일: {data['vol_5d']:.1f}% / 63일: {data['vol_63d']:.1f}%)"
            ),
            "inline": False,
        },
        {"name": "비중 계산", "value": formula, "inline": False},
        {
            "name": f"포트폴리오 (총 {TOTAL_ASSET:,.0f}만원)",
            "value": portfolio_text,
            "inline": False,
        },
    ]

    # 전월 비교
    if change_text:
        fields.append({"name": "전월 대비 변화", "value": change_text, "inline": False})

    # SMA 근접 경고 (±3%)
    if abs(sma_dist) < 3:
        if data["is_on"]:
            warning = f"⚠️ QQQ가 SMA 대비 {sma_dist:+.1f}%로 근접! Off 전환 가능성 주시."
        else:
            warning = f"⚠️ QQQ가 SMA 대비 {sma_dist:+.1f}%로 근접! On 복귀 가능성 주시."
        fields.append({"name": "경고", "value": warning, "inline": False})

    embed = {
        "title": f"📊 GF2 전략 리밸런싱 — {data['date']}",
        "color": color,
        "fields": fields,
        "footer": {"text": "전략 분석 목적 · 투자 조언 아님 · BlackRabbit LAB"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    return embed


# ============================================================
# 디스코드 전송
# ============================================================


def send_discord(embed: dict) -> bool:
    """디스코드 웹훅으로 Embed 전송."""
    if not WEBHOOK_URL:
        print("⚠️  DISCORD_WEBHOOK_URL이 설정되지 않았습니다.")
        print("\n[미리보기]")
        print(json.dumps(embed, indent=2, ensure_ascii=False))
        return False

    payload = {
        "embeds": [embed],
        "username": "GF2 전략봇",
        "avatar_url": "https://em-content.zobj.net/source/twitter/376/chart-increasing_1f4c8.png",
    }

    resp = requests.post(
        WEBHOOK_URL, json=payload, headers={"Content-Type": "application/json"},
        timeout=30,
    )

    if resp.status_code == 204:
        print("✅ 디스코드 알림 전송 완료!")
        return True
    else:
        print(f"❌ 전송 실패: {resp.status_code} {resp.text}")
        return False


# ============================================================
# 메인
# ============================================================


def main():
    # 마지막 금요일 체크 (workflow_dispatch는 스킵)
    if not FORCE_RUN and not is_last_friday_of_month():
        print("⏭️  마지막 금요일이 아닙니다. 스킵합니다.")
        return

    print("GF2 전략 디스코드 알림봇")
    print("=" * 40)

    data, error = calculate()
    if error:
        print(f"❌ {error}")
        sys.exit(1)

    # 콘솔 출력
    print(f"기준일: {data['date']}")
    print(f"QQQ: ${data['price']:.2f} / SMA: ${data['sma']:.2f} ({data['sma_dist_pct']:+.1f}%)")
    print(f"변동성: {data['vol_21d']:.1f}% ({data['vol_label']})")
    print(f"상태: {'ON' if data['is_on'] else 'OFF'}")
    print(f"TQQQ 비중: {data['tqqq_w']*100:.1f}%")

    # 이전 결과 로드 & 비교
    previous = load_last_result()
    change_text = build_change_text(data, previous)

    # Embed 생성 & 전송
    embed = build_embed(data, change_text)
    send_discord(embed)

    # 결과 저장 (다음 달 비교용)
    save_result(data)
    print(f"💾 결과 저장: {LAST_RESULT_PATH}")


if __name__ == "__main__":
    main()
