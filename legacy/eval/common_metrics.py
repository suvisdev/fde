"""평가 스크립트 공용: 속도(지연)·비용 계산.

세 평가 스크립트(run_cls_eval.py, run_ext_eval.py, run_score_eval.py)가 같은 방식으로 속도와 비용을 계산하도록 한 곳에 모았다.

가격 가정 (100만 토큰당 USD, 프롬프트 100K 토큰 이하 기준)
- claude-haiku-5-5: 입력 $0.10, 출력 $0.50
- 캐시 쓰기는 입력 단가의 1.25배, 캐시 읽기는 0.1배
- thinking 토큰은 출력 토큰에 포함되어 과금된다 (response.usage.output_tokens에 이미 들어 있음)
가격은 바뀔 수 있으니 결제 전에 공식 가격표로 확인하고, 바뀌면 PRICES만 고치면 된다.
"""

from __future__ import annotations

import math

# 모델별 단가: 100만 토큰당 USD
PRICES = {
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50},
    # 모델 비교 실험용. 무료 등급 키로 실행하므로 실제 청구액 기준 0원으로 계산한다.
    "gemini-3.1-flash-lite": {"input": 0.0, "output": 0.0},
}
# 참고용: 유료 등급(Standard)으로 바꾸면 적용될 단가 (Gemini Developer API 가격표, 2026-11-24 확인). 비용 계산에는 쓰지 않는다.
PAID_REFERENCE = {
    "gemini-3.1-flash-lite": {"input": 0.25, "output": 1.50},
}
CACHE_WRITE_MULT = 1.25
CACHE_READ_MULT = 0.10


def cost_usd(model: str, input_tokens: float, output_tokens: float,
             cache_read_tokens: float = 0, cache_write_tokens: float = 0) -> float:
    """요청 하나(또는 토큰 합계)의 비용(USD). 단가를 모르는 모델이면 0.0을 돌려준다."""
    p = PRICES.get(model)
    if p is None:
        return 0.0
    inp = p["input"] / 1_000_000
    out = p["output"] / 1_000_000
    return (
        input_tokens * inp
        + cache_write_tokens * inp * CACHE_WRITE_MULT
        + cache_read_tokens * inp * CACHE_READ_MULT
        + output_tokens * out
    )


def percentile(values, p: float) -> float:
    """선형 보간 백분위수(p는 0~100). 값이 없으면 0.0."""
    xs = sorted(float(v) for v in values)
    if not xs:
        return 0.0
    if len(xs) == 1:
        return xs[0]
    k = (len(xs) - 1) * p / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def latency_summary(latencies) -> dict:
    """지연(초) 요약: 평균, p50, p95, 최댓값."""
    xs = [float(v) for v in latencies]
    if not xs:
        return {"mean": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    return {"mean": sum(xs) / len(xs), "p50": percentile(xs, 50), "p95": percentile(xs, 95), "max": max(xs)}


def cost_summary(model: str, rows, n_correct: int | None = None) -> dict:
    """항목 행들(input_tokens, cache_read_tokens, cache_write_tokens, output_tokens 키)의 비용 요약.

    반환: total_cost_usd, avg_cost_usd(요청당), cost_per_1k_usd(1,000건당), cost_per_correct_usd(정답 1개당; n_correct가 없거나 0이면 0.0)
    """
    def num(r, k):
        v = r.get(k, 0)
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0

    total = sum(
        cost_usd(model, num(r, "input_tokens"), num(r, "output_tokens"), num(r, "cache_read_tokens"), num(r, "cache_write_tokens"))
        for r in rows
    )
    n = len(rows)
    return {
        "total_cost_usd": total,
        "avg_cost_usd": total / n if n else 0.0,
        "cost_per_1k_usd": total / n * 1000 if n else 0.0,
        "cost_per_correct_usd": total / n_correct if n_correct else 0.0,
    }


if __name__ == "__main__":
    # 간단한 자체 점검
    assert abs(cost_usd("claude-haiku-5-5", 1_000_000, 0) - 0.10) < 1e-9
    assert abs(cost_usd("claude-haiku-5-5", 0, 1_000_000) - 0.50) < 1e-9
    assert abs(cost_usd("claude-haiku-5-5", 0, 0, cache_read_tokens=1_000_000) - 0.01) < 1e-9
    assert abs(cost_usd("claude-haiku-5-5", 0, 0, cache_write_tokens=1_000_000) - 0.125) < 1e-9
    assert percentile([1, 2, 3, 4, 5], 50) == 3 and percentile([], 95) == 0.0
    print("common_metrics OK")
