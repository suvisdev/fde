"""검색 실행·채점. 설정(CONFIGS) 하나 = Run 기록표 한 줄.

실행 (fde 폴더에서)
  venv\\Scripts\\python.exe -X utf8 rag\\mine\\run.py r01 r02         dev 180문항 채점 → runs/<설정>.json, runs/log.jsonl
  venv\\Scripts\\python.exe -X utf8 rag\\mine\\run.py r01 r02 --view  + 두 설정을 문항별로 비교하는 화면 runs/<a>_vs_<b>.html
"""
import html
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

from chunk_compare import EVAL, c_fixed, c_recursive, c_recursive_head, c_semantic, c_structure, coverage, join_pages, load_sections, page_at, strip_marks
from kind_chunk import c_by_kind


def device():
    """GPU가 있으면 cuda (venv_gpu), 없으면 cpu (venv). 정밀도는 둘 다 fp32."""
    import torch
    return "cuda" if torch.cuda.is_available() else "cpu"

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs"

CONFIGS = {
    "r01": {"desc": "베이스라인: docling + ④ 구조 기반 통일 + BM25", "chunk": "uniform", "search": "bm25"},
    "r02": {"desc": "r01 + 종류별 청킹(표 전용·안내 재귀)", "chunk": "kind", "search": "bm25"},
    # 청킹 후보 비교 (사용자가 청킹을 고르기 위한 측정, 검색은 r01과 같은 BM25)
    "r03": {"desc": "청킹 후보: ① 고정 500자", "chunk": "fixed", "search": "bm25"},
    "r04": {"desc": "청킹 후보: ② 고정 500자 + 겹침 100", "chunk": "overlap", "search": "bm25"},
    "r05": {"desc": "청킹 후보: ③ 재귀 500/100", "chunk": "recursive", "search": "bm25"},
    "r06": {"desc": "청킹 후보: ⑤ 의미 기반", "chunk": "semantic", "search": "bm25"},
    "r07": {"desc": "청킹 후보: ③ 재귀 + 구조(제목 앞에서 먼저 자름)", "chunk": "recursive_head", "search": "bm25"},
    # 메타데이터 후보 (청킹은 r07로 확정, 12-01). meta: 붙일 것, meta_out: 제출 문단에도 넣나
    "r08": {"desc": "메타 후보: r07 + 특약·구간 이름 (검색할 때만)", "chunk": "recursive_head", "search": "bm25", "meta": "sec"},
    "r09": {"desc": "메타 후보: r07 + 이름 + 조항 제목 (검색할 때만)", "chunk": "recursive_head", "search": "bm25", "meta": "sec_title"},
    "r10": {"desc": "메타 후보: r07 + 특약·구간 이름 (제출 문단에도)", "chunk": "recursive_head", "search": "bm25", "meta": "sec", "meta_out": True},
    "r11": {"desc": "메타 후보: r07 + 이름 + 조항 제목 (제출 문단에도)", "chunk": "recursive_head", "search": "bm25", "meta": "sec_title", "meta_out": True},
    # 벡터 검색 후보 (청킹 r07 + 메타 r10 확정, 12-01). 벡터만 단독으로 비교 (하이브리드는 다음)
    "r12": {"desc": "벡터 후보: bge-m3 (꼬리표 포함 글을 임베딩)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "search": "vec", "model": "BAAI/bge-m3"},
    "r13": {"desc": "벡터 후보: multilingual-e5-small", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "search": "vec", "model": "intfloat/multilingual-e5-small"},
    "r14": {"desc": "벡터 후보: ko-sroberta-multitask", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "search": "vec", "model": "jhgan/ko-sroberta-multitask"},
    # 하이브리드 후보 (벡터 r12 확정, 12-01): BM25(r10) + bge-m3(r12) 결과 합치기
    "r16": {"desc": "하이브리드 후보: RRF(k=60), 각 Top-20", "search": "hybrid", "fuse": "rrf", "depth": 20, "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3"},
    "r17": {"desc": "하이브리드 후보: RRF(k=60), 각 Top-50", "search": "hybrid", "fuse": "rrf", "depth": 50, "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3"},
    "r18": {"desc": "하이브리드 후보: 점수 합 BM25 0.5 + 벡터 0.5 (0~1로 맞춤), 각 Top-50", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3"},
    "r19": {"desc": "하이브리드 후보: 점수 합 BM25 0.3 + 벡터 0.7 (0~1로 맞춤), 각 Top-50", "search": "hybrid", "fuse": "sum", "w_bm25": 0.3, "depth": 50, "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3"},
    # 특약 필터 후보 (하이브리드 r18 확정, 12-01)
    "r20": {"desc": "특약 필터 후보: 정식 이름 그대로 찾기 + 거르기", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "exact"},
    "r21": {"desc": "특약 필터 후보: 다른 특약은 거르기 + 그 특약 가산점 +0.1", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1},
    "r22": {"desc": "특약 필터 후보: 다른 특약은 거르기 + 그 특약 가산점 +0.2", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.2},
    "r23": {"desc": "특약 필터 후보: 다른 특약은 거르기 + 그 특약 가산점 +0.3", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.3},
    # 리랭커 후보 (특약 필터 r21 확정, 12-01): r21 후보 20개를 다시 채점. w_rr = 리랭커 점수 비율 (0~1로 맞춘 뒤 합)
    "r24": {"desc": "리랭커 후보: bge-reranker-v2-m3, 후보 20, 하이브리드 0.5 + 리랭커 0.5", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "BAAI/bge-reranker-v2-m3", "rr_n": 20, "w_rr": 0.5},
    "r25": {"desc": "리랭커 후보: mmarco-mMiniLMv2, 후보 20, 하이브리드 0.5 + 리랭커 0.5", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "rr_n": 20, "w_rr": 0.5},
    "r26": {"desc": "리랭커 참고: bge-reranker-v2-m3, 후보 20, 리랭커 점수만", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "BAAI/bge-reranker-v2-m3", "rr_n": 20, "w_rr": 1.0},
    "r27": {"desc": "리랭커 참고: mmarco-mMiniLMv2, 후보 20, 리랭커 점수만", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "rr_n": 20, "w_rr": 1.0},
    # 중복 제거 후보 (사용자 12-01: 글자 겹침 AND 벡터 유사도, 점수 높은 것 남기고 리랭커 후보 20개 중 다음 순위로 채움)
    "r28": {"desc": "중복 제거 후보 (r25 위): 글자 겹침 ≥0.7 이고 벡터 유사도 ≥0.9면 중복", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "rr_n": 20, "w_rr": 0.5, "dedup": [0.7, 0.9]},
    "r29": {"desc": "중복 제거 후보 (r25 위): 글자 겹침 ≥0.6 이고 벡터 유사도 ≥0.85면 중복", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "rr_n": 20, "w_rr": 0.5, "dedup": [0.6, 0.85]},
    "r30": {"desc": "중복 제거 후보 (r25 위): 글자 겹침 ≥0.8 이고 벡터 유사도 ≥0.95면 중복", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "rr_n": 20, "w_rr": 0.5, "dedup": [0.8, 0.95]},
    # 짧은 청크 합치기 비교 (r29 확정 뒤, 12-01)
    "r31": {"desc": "r29 + 150자 미만 청크를 같은 구간 이웃과 합치기", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "rr_n": 20, "w_rr": 0.5, "dedup": [0.6, 0.85], "merge": True},
    "r32": {"desc": "r29 + '## 제목'만 있는 청크를 바로 뒤 청크에 붙이기 (본문끼리는 안 합침)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "rr_n": 20, "w_rr": 0.5, "dedup": [0.6, 0.85], "merge": "titles"},
    # 다양성 후보 (사용자 12-01: Top-5에 종류 섞기). MMR이 거의 같은 청크도 밀어내므로 중복 제거 대신 씀
    "r33": {"desc": "다양성 후보: r25 + MMR λ=0.9 (중복 제거 대신)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "rr_n": 20, "w_rr": 0.5, "mmr": 0.9},
    "r34": {"desc": "다양성 후보: r25 + MMR λ=0.8 (중복 제거 대신)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "rr_n": 20, "w_rr": 0.5, "mmr": 0.8},
    "r35": {"desc": "다양성 후보: r25 + MMR λ=0.7 (중복 제거 대신)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rerank": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "rr_n": 20, "w_rr": 0.5, "mmr": 0.7},
    # 리랭커 교체 (사용자 12-01: bge-reranker 단독, r32 위)
    "r36": {"desc": "r32 + 리랭커 bge-reranker-v2-m3 단독 (하이브리드와 안 섞음)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "rr_n": 20, "dedup": [0.6, 0.85], "merge": "titles", "rerank": "BAAI/bge-reranker-v2-m3", "w_rr": 1.0},
    # 리랭커 모델·후보 수 (사용자 12-01: 모델 바꾸기 + 후보 늘려 Top-5 밖 문항 노리기)
    "r37": {"desc": "r36 + 한국어 리랭커 (bge-reranker-v2-m3-ko, 후보 20)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20},
    "r38": {"desc": "r36 + 후보 30 (bge-reranker-v2-m3, 후보 30)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "BAAI/bge-reranker-v2-m3", "rr_n": 30},
    "r39": {"desc": "r36 + 후보 50 (bge-reranker-v2-m3, 후보 50)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "BAAI/bge-reranker-v2-m3", "rr_n": 50},
    "r40": {"desc": "r36 + 한국어 리랭커 + 후보 50 (bge-reranker-v2-m3-ko, 후보 50)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 50},
    # 파서·청킹 (사용자 12-01: A 표 풀기, B 그림 OCR, A+B 따로 재기)
    "r41": {"desc": "r37 + A 표를 행마다 [머리글: 값]으로 풀기", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "table": "rows"},
    "r42": {"desc": "r37 + B 그림 OCR 정제본 (pages_clean_ocr)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "pages": "pages_clean_ocr.json"},
    "r43": {"desc": "r37 + A 표 풀기 + B 그림 OCR", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "table": "rows", "pages": "pages_clean_ocr.json"},
    # 목차 구역 가산점 (사용자 12-01: 거르지 말고 점수로, 어느 구역인지 결과에 표시)
    "r44": {"desc": "r37 + 조항 구역 가산점 0.1 (리랭커 뒤)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "region": "clause", "beta": 0.1},
    "r45": {"desc": "r37 + 조항 구역 가산점 0.2 (리랭커 뒤)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "region": "clause", "beta": 0.2},
    "r46": {"desc": "r37 + 구간(주계약·특약·요약서) 구역 가산점 0.1 (리랭커 뒤)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "region": "section", "beta": 0.1},
    # 제목 붙이기 확장 (사용자 12-01: 1번, 500자 넘어도 붙이고 넘친 뒤쪽은 다음 청크로)
    "r47": {"desc": "r37 + 제목만 청크를 무조건 뒤에 붙이고 넘치면 다시 자르기", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "merge": "titles_force"},
    # 리랭커 두 개 섞기 (사용자 12-01)
    "r48": {"desc": "r37 + 리랭커 섞기 한국어 0.7 : bge 0.3", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "rerank2": "BAAI/bge-reranker-v2-m3", "w_rr2": 0.3},
    "r49": {"desc": "r37 + 리랭커 섞기 한국어 0.5 : bge 0.5", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "rerank2": "BAAI/bge-reranker-v2-m3", "w_rr2": 0.5},
    "r50": {"desc": "r37 + 리랭커 섞기 한국어 0.3 : bge 0.7", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "rerank2": "BAAI/bge-reranker-v2-m3", "w_rr2": 0.7},
    # 질문 보강 (사용자 12-01): 특약 별칭 사전
    "r51": {"desc": "r37 + 특약 별칭 사전 (짧은 이름·뜻으로 부르는 말도 특약 필터에)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "alias": True},
    "r52": {"desc": "r37 + 동의어 사전 (일상어에 약관 용어 덧붙여 검색)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "synonym": True},
    "r53": {"desc": "r51 + 동의어 사전 (별칭 + 동의어)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "alias": True, "synonym": True},
    # 중복 제거 기준 다시 맞추기 (사용자 12-01, 한국어 리랭커 위; r37은 0.6/0.85)
    "r54": {"desc": "r37 + 중복 제거 중복 제거 없음", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20},
    "r55": {"desc": "r37 + 중복 제거 느슨하게 글자 0.5·벡터 0.8", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "dedup": [0.5, 0.8]},
    "r56": {"desc": "r37 + 중복 제거 글자 0.7·벡터 0.9", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "dedup": [0.7, 0.9]},
    "r57": {"desc": "r37 + 중복 제거 엄격하게 글자 0.8·벡터 0.95", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "merge": "titles", "w_rr": 1.0, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rr_n": 20, "dedup": [0.8, 0.95]},
    # 요약서 감점 (사용자 12-01: 요약서가 본문 정답을 이기는 문제)
    "r58": {"desc": "r37 + 약관 요약서 감점 0.05", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "penalty": 0.05},
    "r59": {"desc": "r37 + 약관 요약서 감점 0.1", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "penalty": 0.1},
    "r60": {"desc": "r37 + 약관 요약서 감점 0.2", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "penalty": 0.2},
    "r61": {"desc": "r36 + 약관 요약서 감점 0.1", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "BAAI/bge-reranker-v2-m3", "penalty": 0.1},
    # Hit@1 탐색: 리랭커 입력에 [구간 > 조항 제목] (사용자 12-01)
    "r62": {"desc": "r37 + 리랭커 입력에 조항 제목", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rr_ctx": True, "rerank": "dragonkue/bge-reranker-v2-m3-ko"},
    "r63": {"desc": "r36 + 리랭커 입력에 조항 제목", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rr_ctx": True, "rerank": "BAAI/bge-reranker-v2-m3"},
    # Hit@1 탐색 1번: 질문마다 두 리랭커 중 더 확신하는 쪽 (사용자 12-01, r37 기본)
    "r64": {"desc": "r37 + 리랭커 고르기 (prob, B가 0.0 이상 더 확신할 때 bge)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "pick": "prob", "pick_delta": 0.0},
    "r65": {"desc": "r37 + 리랭커 고르기 (prob, B가 0.1 이상 더 확신할 때 bge)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "pick": "prob", "pick_delta": 0.1},
    "r66": {"desc": "r37 + 리랭커 고르기 (margin, B가 0.0 이상 더 확신할 때 bge)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "pick": "margin", "pick_delta": 0.0},
    "r67": {"desc": "r37 + 리랭커 고르기 (margin, B가 0.1 이상 더 확신할 때 bge)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "pick": "margin", "pick_delta": 0.1},
    # 조항 제목(r62·r63) + 리랭커 고르기(r64) 합치기 (사용자 12-01)
    "r68": {"desc": "두 리랭커 모두 조항 제목 보고 채점 + 더 확신하는 쪽 고르기 (prob)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "rr_ctx": True, "pick": "prob"},
    "r69": {"desc": "두 리랭커 모두 조항 제목 보고 채점 + 고르기 (margin)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "rr_ctx": True, "pick": "margin"},
    # Hit@1 1번: 제출 문단 창 다시 자르기 (사용자 12-01, r68 위)
    "r70": {"desc": "r68 + 창 다시 자르기 (±100~300자, 순서 그대로)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "rr_ctx": True, "pick": "prob", "window": [-300, -200, -100, 100, 200, 300]},
    "r71": {"desc": "r68 + 창 다시 자르기 + 창 점수로 순서 다시", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "rr_ctx": True, "pick": "prob", "window": [-300, -200, -100, 100, 200, 300], "resort": True},
    "r72": {"desc": "r68 + 창 다시 자르기 (±50~150자, 순서 그대로)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "rr_ctx": True, "pick": "prob", "window": [-150, -100, -50, 50, 100, 150]},
    # Hit@1 2번: Haiku로 Top-5 다시 고르기 (사용자 12-01, API 비용 OK)
    "r73": {"desc": "r68 + Haiku가 Top-5 순서 전체를 다시", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "rr_ctx": True, "pick": "prob", "llm_rr": "order"},
    "r74": {"desc": "r68 + Haiku가 고른 1개만 1위로", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "model": "BAAI/bge-m3", "search": "hybrid", "fuse": "sum", "w_bm25": 0.5, "depth": 50, "rider": "mix", "boost": 0.1, "dedup": [0.6, 0.85], "merge": "titles", "w_rr": 1.0, "rr_n": 20, "rerank": "dragonkue/bge-reranker-v2-m3-ko", "rerank2": "BAAI/bge-reranker-v2-m3", "rr_ctx": True, "pick": "prob", "llm_rr": "top1"},
    "r15": {"desc": "벡터 후보: bge-m3 (꼬리표 없이 원문만 임베딩)", "chunk": "recursive_head", "meta": "sec", "meta_out": True, "search": "vec", "model": "BAAI/bge-m3", "embed_raw": True},
}
CHUNKERS = {"uniform": c_structure, "fixed": c_fixed, "overlap": lambda t: c_fixed(t, overlap=100),
            "recursive": c_recursive, "recursive_head": c_recursive_head, "semantic": c_semantic}


# ---------------- 청크 ----------------
def _titles(text):
    """구간 글에서 '## 제목' 줄의 (시작 위치, 제목) 목록."""
    out, pos = [], 0
    for ln in text.split("\n"):
        if ln.startswith("## "):
            out.append((pos, ln[3:].strip()))
        pos += len(ln) + 1
    return out


def _title_only(t):
    """조각의 내용이 '## 제목' 줄뿐인가 (빈 줄 제외)."""
    lines = [ln for ln in t.split("\n") if ln.strip()]
    return bool(lines) and all(ln.startswith("## ") for ln in lines)


def merge_titles(text, pieces, head_len, size=500, force=False):
    """제목만 있는 청크를 뒤 청크에 붙인다. force=True(사용자 12-01, 1번 방식)면 500자를 넘어도 붙이고,
    넘치는 뒤쪽은 줄·문장·띄어쓰기 경계에서 잘라 다음 청크로 넘긴다 → 제목만 남는 청크 0개."""
    spans = [[a, a + len(t)] for a, t in pieces]
    i = 0
    while i < len(spans) - 1:
        a, e = spans[i][0], spans[i + 1][1]
        if not _title_only(text[spans[i][0]:spans[i][1]]):
            i += 1
        elif len(strip_marks(text[a:e])) + head_len <= size:
            spans[i] = [a, e]; del spans[i + 1]
        elif force:
            lim = a + size - head_len            # 원문 길이로 자르면 표시(##, |)를 지운 뒤엔 더 짧아져 500자를 넘지 않음
            low = spans[i][1] + 50                # 제목 뒤 본문을 최소 50자는 붙임
            cut = next((p for sep in ("\n", ". ", " ") for p in [text.rfind(sep, low, lim)] if p != -1), lim)
            cut += 1 if text[cut:cut + 1] in ("\n", " ") else (2 if text[cut:cut + 2] == ". " else 0)
            spans[i] = [a, cut]; spans[i + 1] = [cut, e]
            i += 1
        else:
            i += 1
    return [(a, text[a:e]) for a, e in spans if text[a:e].strip()]


def merge_short(text, pieces, head_len, min_len=150, size=500):
    """같은 구간 안에서 150자 미만 조각을 뒤 조각과(안 되면 앞 조각과) 합친다. 합친 글은 원문 text[시작:끝]이라 겹침이 두 번 들어가지 않는다.
    꼬리표까지 500자를 넘으면 합치지 않고 그대로 둔다."""
    spans = [[a, a + len(t)] for a, t in pieces]
    L = lambda sp: len(strip_marks(text[sp[0]:sp[1]]))
    i = 0
    while i < len(spans):
        if L(spans[i]) >= min_len:
            i += 1
            continue
        if i + 1 < len(spans) and L([spans[i][0], spans[i + 1][1]]) + head_len <= size:
            spans[i] = [spans[i][0], spans[i + 1][1]]
            del spans[i + 1]                     # 합친 뒤에도 짧으면 한 번 더 본다
        elif i > 0 and L([spans[i - 1][0], spans[i][1]]) + head_len <= size:
            spans[i - 1] = [spans[i - 1][0], spans[i][1]]
            del spans[i]
        else:
            i += 1
    return [(a, text[a:e]) for a, e in spans]


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def linearize_tables(text):
    """사용자 12-01 A안: 표의 각 행을 '머리글: 값 · 머리글: 값' 한 줄로. 첫 행을 머리글로 보고,
    머리글과 같은 값(합친 칸 반복)이나 빈 칸은 뺀다. 행마다 머리글이 붙으니 표가 청크 경계에서 잘려도 뜻이 남는다."""
    out, head = [], None
    for line in text.split("\n"):
        if not line.startswith("|"):
            head = None
            out.append(line)
            continue
        cells = _cells(line)
        if head is None:
            head = cells
            continue
        parts = [f"{h}: {c}" if h and h != c else c for h, c in zip(head + [""] * len(cells), cells) if c]
        out.append(" · ".join(parts))
    return "\n".join(out)


SEC_TEXT = {}   # 구간 이름 → (이어 붙인 원문, 쪽 시작 위치, 제목 목록, 꼬리표)  — Window 단계가 창을 다시 자를 때 씀


def make_chunks(mode, meta=None, meta_out=False, merge=False, table=None, pages_file="pages_clean.json"):
    """meta: None | 'sec'(특약·구간 이름) | 'sec_title'(이름 + 청크 시작 위치 바로 앞의 제목).
    search_text = 검색기가 보는 글, text = 제출·채점하는 문단(500자까지)."""
    secs = load_sections(pages_file)
    pages = json.loads((HERE / pages_file).read_text(encoding="utf-8"))
    kind_of = {v["section"]: v["kind"] for v in pages.values()}
    out = []
    for name, plist in secs.items():
        if table == "rows":
            plist = [(p, linearize_tables(t)) for p, t in plist]
        text, starts = join_pages(plist)
        titles = _titles(text)
        SEC_TEXT[name] = (text, starts, titles, f"[{name}] " if meta else "", meta_out)
        pieces = CHUNKERS[mode](text) if mode in CHUNKERS else [(a, t) for a, t, _ in c_by_kind(text, kind_of[name])]
        if merge in ("titles", "titles_force"):
            pieces = merge_titles(text, pieces, len(f"[{name}] ") if meta else 0, force=merge == "titles_force")
        elif merge:
            pieces = merge_short(text, pieces, len(f"[{name}] ") if meta else 0)
        for a, t in pieces:
            s = strip_marks(t)
            if not s:
                continue
            title = next((h for p, h in reversed(titles) if p <= a), "")
            head = ""
            if meta == "sec":
                head = f"[{name}] "
            elif meta == "sec_title":
                head = f"[{name} > {title}] " if title else f"[{name}] "
            body = (head + s)[:500] if meta_out else s
            out.append({"id": len(out), "section": name, "title": title, "kind": kind_of[name], "page": page_at(starts, a),
                        "text": body, "search_text": head + s, "start": a})
    return out


# ---------------- BM25 ----------------
_kiwi = None
KEEP = ("NN", "VV", "VA", "XR", "SL", "SN", "SH", "MM")   # 명사·동사·형용사 어근·외국어·숫자·한자


def tokenize(text):
    global _kiwi
    if _kiwi is None:
        from kiwipiepy import Kiwi
        _kiwi = Kiwi()
    return [t.form for t in _kiwi.tokenize(text) if t.tag.startswith(KEEP)]


class BM25:
    def __init__(self, chunks):
        from rank_bm25 import BM25Okapi
        self.chunks = chunks
        self.bm = BM25Okapi([tokenize(c.get("search_text", c["text"])) for c in chunks])

    def search(self, q, k=5):
        import numpy as np
        sc = self.bm.get_scores(tokenize(q))
        idx = np.argsort(-sc)[:k]
        return [(int(i), float(sc[i])) for i in idx]


# ---------------- 벡터 ----------------
class Vec:
    """청크와 질문을 같은 임베딩 모델로 벡터로 바꾸고, 코사인 유사도 순으로 찾는다. 청크 벡터는 cache/에 저장."""
    def __init__(self, chunks, model, raw=False):
        import hashlib
        import numpy as np
        from sentence_transformers import SentenceTransformer
        self.e5 = "e5" in model
        self.m = SentenceTransformer(model, device=device())
        texts = [c["search_text"].split("] ", 1)[-1] if raw else c["search_text"] for c in chunks]   # raw: 꼬리표 떼고
        key = hashlib.md5(("\n\x00".join(texts) + model).encode()).hexdigest()[:12]
        cp = HERE / "cache" / f"emb_{model.split('/')[-1]}_{key}.npy"
        if cp.exists():
            self.v = np.load(cp)
        else:
            self.v = self.m.encode([("passage: " + t) if self.e5 else t for t in texts], batch_size=16,
                                   normalize_embeddings=True, show_progress_bar=True)
            cp.parent.mkdir(exist_ok=True)
            np.save(cp, self.v)

    def search(self, q, k=5):
        import numpy as np
        qv = self.m.encode([("query: " + q) if self.e5 else q], normalize_embeddings=True)[0]
        sc = self.v @ qv
        idx = np.argsort(-sc)[:k]
        return [(int(i), float(sc[i])) for i in idx]


# ---------------- 하이브리드 ----------------
class Hybrid:
    """BM25와 벡터에서 각각 depth개를 뽑아 합친다.
    rrf: 순위만 씀, r위면 1/(60+r)점을 더함. sum: 각자 점수를 후보 안에서 0~1로 맞춘 뒤 가중합."""
    def __init__(self, chunks, cfg):
        self.bm, self.vec = BM25(chunks), Vec(chunks, cfg["model"])
        self.fuse, self.depth, self.w = cfg["fuse"], cfg.get("depth", 20), cfg.get("w_bm25", 0.5)

    def search(self, q, k=5):
        lists = [self.bm.search(q, self.depth), self.vec.search(q, self.depth)]
        tot = defaultdict(float)
        if self.fuse == "rrf":
            for lst in lists:
                for r, (i, _) in enumerate(lst):
                    tot[i] += 1 / (60 + r + 1)
        else:
            for lst, w in zip(lists, (self.w, 1 - self.w)):
                hi, lo = lst[0][1], lst[-1][1]
                for i, sc in lst:
                    tot[i] += w * ((sc - lo) / (hi - lo) if hi > lo else 1)
        return sorted(tot.items(), key=lambda x: -x[1])[:k]


# ---------------- 특약 필터 ----------------
RIDERS = ["보철치료보장특약A10", "크라운치료보장특약A10", "특정임플란트치조골이식술치료보장특약A10", "보험금 대리청구 지정서비스특약Ⅱ",
          "신한단체취급보험료할인특약Ⅱ", "장애인전용보험전환특약", "특정신체부위·질병보장제한부 인수특약", "표준하체인수특약"]


# 사용자 12-01 질문 보강: 정식 이름이 아니어도 특약을 알아보는 별칭 (공백 지운 질문에 정규식).
# 짧은 이름(A10·Ⅱ 빠짐)과 뜻으로 부르는 말. '크라운'·'임플란트'처럼 주계약에도 있는 말은 넣지 않는다.
ALIASES = [
    (r"보철치료보장특약", "보철치료보장특약A10"),
    (r"크라운치료보장특약", "크라운치료보장특약A10"),
    (r"치조골이식술치료보장특약|임플란트뼈이식특약|뼈이식특약", "특정임플란트치조골이식술치료보장특약A10"),
    (r"대리청구|대신청구", "보험금 대리청구 지정서비스특약Ⅱ"),
    (r"단체취급|단체할인", "신한단체취급보험료할인특약Ⅱ"),
    (r"장애인전용|장애인등록", "장애인전용보험전환특약"),
    (r"특정신체부위|부위.{0,8}(보장에서빼|보장을빼|제외하고가입|보장제한)", "특정신체부위·질병보장제한부 인수특약"),
    (r"표준하체", "표준하체인수특약"),
]


def riders_in(q, alias=False):
    nq = q.replace(" ", "")
    names = {r for r in RIDERS if r.replace(" ", "") in nq}
    if alias and not names:
        names = {name for pat, name in ALIASES if re.search(pat, nq)}
    return names


# 사용자 12-01 D안: 일상어 → 약관 용어 동의어 (보험 약관 일반에 쓰는 말 위주). 질문에 덧붙여 검색만 하고, 리랭커는 원래 질문을 본다.
SYNONYMS = [
    (r"(보험료|가입금액|보험금액|보장금액)[을를]?\s*(줄이|낮추)", "감액"),
    (r"되살리|다시\s*살리|살려", "부활 효력회복"),
    (r"돌려받|돌려주|환급", "해약환급금 반환"),
    (r"밀리|밀려|못\s*내|안\s*내|미납", "연체 납입최고"),
    (r"독촉", "납입최고"),
    (r"틀니", "가철성의치"),
    (r"브릿지", "고정성가공의치"),
    (r"젖니", "유치"),
    (r"어른\s*이|성인\s*치아", "영구치"),
    (r"신경\s*치료", "치수치료"),
    (r"스케일링", "치석제거"),
    (r"사랑니", "제3대구치"),
    (r"잇몸\s*뼈|뼈\s*이식", "치조골 이식"),
    (r"메인\s*보험|기본\s*계약|본\s*보험|원래\s*보험", "주계약"),
    (r"알리지\s*않|안\s*알리|숨기|숨긴", "계약 전 알릴 의무 고지"),
    (r"대신\s*청구", "대리청구인"),
    (r"보장(이)?\s*(안|제외|빠지)", "면책 보장하지 않는"),
    (r"끝나|만기", "보험기간 만료"),
    (r"이자", "적립이율 지급이자"),
]


def expand(q):
    add = [t for pat, t in SYNONYMS if re.search(pat, q)]
    return q + (" " + " ".join(add) if add else "")


class Expand:
    """검색 엔진에는 동의어를 덧붙인 질문을 넘긴다 (뒤 단계 리랭커는 원래 질문으로 채점)."""
    def __init__(self, eng):
        self.eng = eng

    def search(self, q, k=5):
        return self.eng.search(expand(q), k)


class RiderFilter:
    """질문에 특약 이름이 있으면(공백 무시, alias=True면 별칭도) 그 특약 구간으로 좁힌다. 없으면 그대로."""
    def __init__(self, eng, chunks, mode="exact", boost=0.0, alias=False):
        self.eng, self.chunks, self.mode, self.boost, self.alias = eng, chunks, mode, boost, alias

    def search(self, q, k=5):
        names = riders_in(q, self.alias)
        if not names:
            return self.eng.search(q, k)
        cand = self.eng.search(q, 1000)
        if self.mode == "exact":     # 거르기: 그 특약만
            return [(i, sc) for i, sc in cand if self.chunks[i]["section"] in names][:k]
        # mix: 이름이 안 나온 다른 특약은 거르고, 그 특약은 가산점, 특약이 아닌 구간(요약서·주계약·분류표 등)은 그대로
        out = [(i, sc + self.boost if self.chunks[i]["section"] in names else sc) for i, sc in cand
               if self.chunks[i]["section"] in names or self.chunks[i]["section"] not in RIDERS]
        return sorted(out, key=lambda x: -x[1])[:k]


# ---------------- 리랭커 ----------------
class Rerank:
    """앞 단계 후보 n개를 cross-encoder로 (질문, 청크) 한 쌍씩 다시 채점.
    최종 점수 = (1-w)·앞 단계 점수 + w·리랭커 점수 (둘 다 후보 안에서 0~1로 맞춤). 리랭커 점수는 cache/에 저장."""
    def __init__(self, eng, chunks, cfg):
        import hashlib
        self.eng, self.chunks, self.n, self.w, self.name = eng, chunks, cfg["rr_n"], cfg["w_rr"], cfg["rerank"]
        # rr_ctx (사용자 12-01 Hit@1 탐색): 리랭커가 보는 글 앞에 [구간 > 조항 제목]을 붙인다. 제출 문단은 그대로.
        ctx = cfg.get("rr_ctx")
        self.textf = (lambda c: f"[{c['section']} > {c['title']}] " + re.sub(r"^\[[^\]]*\]\s*", "", c["text"])) if ctx else (lambda c: c["text"])
        self.cp = HERE / "cache" / f"rr_{self.name.split('/')[-1]}.json"
        self.cache = json.loads(self.cp.read_text(encoding="utf-8")) if self.cp.exists() else {}
        self.h = lambda q, t: hashlib.md5((q + "\x00" + t).encode()).hexdigest()
        self.model = None

    def _scores(self, q, idx):
        keys = [self.h(q, self.textf(self.chunks[i])) for i in idx]
        todo = [(k, i) for k, i in zip(keys, idx) if k not in self.cache]
        if todo:
            if self.model is None:
                from sentence_transformers import CrossEncoder
                self.model = CrossEncoder(self.name, device=device(), max_length=512)
            sc = self.model.predict([(q, self.textf(self.chunks[i])) for _, i in todo], batch_size=8)
            for (k, _), v in zip(todo, sc):
                self.cache[k] = float(v)
            self.cp.write_text(json.dumps(self.cache), encoding="utf-8")
        return [self.cache[k] for k in keys]

    def search(self, q, k=5):
        cand = self.eng.search(q, self.n)
        if not cand:
            return cand
        idx = [i for i, _ in cand]
        norm = lambda xs: [(x - min(xs)) / (max(xs) - min(xs)) if max(xs) > min(xs) else 1.0 for x in xs]
        a, b = norm([s for _, s in cand]), norm(self._scores(q, idx))
        tot = [(i, (1 - self.w) * x + self.w * y) for i, x, y in zip(idx, a, b)]
        return sorted(tot, key=lambda x: -x[1])[:k]


class Pick:
    """사용자 12-01 Hit@1 탐색 1번: 같은 후보 n개를 리랭커 두 개(A=기본, B)로 채점하고, 질문마다 더 확신하는 쪽 순위를 쓴다.
    확신 = 1위 점수를 시그모이드로 바꾼 값(prob) 또는 1·2위 차이(margin). B가 A보다 delta 이상 확신할 때만 B로 바꾼다."""
    def __init__(self, eng, chunks, cfg):
        import math
        self.eng, self.n, self.rule, self.delta = eng, cfg.get("rr_n", 20), cfg["pick"], cfg.get("pick_delta", 0.0)
        ctx = cfg.get("rr_ctx")    # 두 리랭커 모두 [구간 > 조항 제목]을 보고 채점 (r68~)
        self.A = Rerank(None, chunks, {"rr_n": self.n, "w_rr": 1.0, "rerank": cfg["rerank"], "rr_ctx": ctx})
        self.B = Rerank(None, chunks, {"rr_n": self.n, "w_rr": 1.0, "rerank": cfg["rerank2"], "rr_ctx": ctx})
        self.sig = lambda x: 1 / (1 + math.exp(-x))
        self.used_b = 0

    def conf(self, raw):
        p = sorted((self.sig(x) for x in raw), reverse=True)
        return p[0] if self.rule == "prob" else p[0] - (p[1] if len(p) > 1 else 0)

    def search(self, q, k=5):
        cand = self.eng.search(q, self.n)
        if not cand:
            return cand
        idx = [i for i, _ in cand]
        ra, rb = self.A._scores(q, idx), self.B._scores(q, idx)
        raw = rb if self.conf(rb) > self.conf(ra) + self.delta else ra
        self.used_b += raw is rb
        self.last = self.B if raw is rb else self.A     # Window 단계가 같은 리랭커로 창을 채점
        return sorted(zip(idx, raw), key=lambda t: -t[1])[:k]


# ---------------- 중복 제거 ----------------
def _bigrams(t):
    import re
    t = re.sub(r"[\s\W_]", "", re.sub(r"^\[[^\]]*\]\s*", "", t))      # 꼬리표 떼고, 공백·문장부호 빼고
    return {t[i:i + 2] for i in range(len(t) - 1)}


class SectionPenalty:
    """사용자 12-01 1번: 리랭커 뒤, 특정 구간(약관 요약서) 청크 점수에서 p를 뺀다 (후보 안 0~1 점수 기준).
    같은 내용이 요약서와 본문에 다 있을 때 본문을 앞에 두려는 것."""
    def __init__(self, eng, chunks, sections, p, n=20):
        self.eng, self.chunks, self.sections, self.p, self.n = eng, chunks, set(sections), p, n

    def search(self, q, k=5):
        cand = self.eng.search(q, self.n)
        if not cand:
            return cand
        sc = [x for _, x in cand]
        hi, lo = max(sc), min(sc)
        out = [(i, ((x - lo) / (hi - lo) if hi > lo else 1.0) - (self.p if self.chunks[i]["section"] in self.sections else 0))
               for i, x in cand]
        return sorted(out, key=lambda t: -t[1])[:k]


class Region:
    """사용자 12-01: 목차 구역을 거르지 않고 가산점으로. 후보 n개를 구역별로 묶어 구역 점수(소속 청크 점수 합)를 매기고,
    가장 높은 구역을 1로 맞춘 뒤 청크 점수 + beta x 구역 점수. key='clause'는 (구간, 조항 제목), 'section'은 구간.
    질문마다 1등 구역을 last_region에 남겨 결과에 보이게 한다."""
    def __init__(self, eng, chunks, key, beta, n=20):
        self.eng, self.chunks, self.key, self.beta, self.n = eng, chunks, key, beta, n
        self.last_region = ""

    def region(self, i):
        c = self.chunks[i]
        return f"{c['section']} > {c['title']}" if self.key == "clause" else c["section"]

    def search(self, q, k=5):
        cand = self.eng.search(q, self.n)
        if not cand:
            return cand
        sc = [x for _, x in cand]
        hi, lo = max(sc), min(sc)
        norm = {i: (x - lo) / (hi - lo) if hi > lo else 1.0 for i, x in cand}
        g = defaultdict(float)
        for i, _ in cand:
            g[self.region(i)] += norm[i]
        top_g = max(g.values()) or 1.0
        self.last_region = max(g, key=g.get)
        out = sorted(((i, norm[i] + self.beta * g[self.region(i)] / top_g) for i, _ in cand), key=lambda t: -t[1])
        return out[:k] if k < self.n else out


class Dedup:
    """앞 단계 순위대로 하나씩 담되, 이미 담은 청크와 글자 겹침 ≥ a 이고 벡터 유사도 ≥ b면 중복이라 건너뛴다.
    점수 높은 쪽이 먼저 담기므로 높은 것이 남고, 빈자리는 다음 순위 후보가 채운다."""
    def __init__(self, eng, chunks, vecs, a, b, n=20):
        self.eng, self.chunks, self.v, self.a, self.b, self.n = eng, chunks, vecs, a, b, n
        self.bg = {}

    def _g(self, i):
        if i not in self.bg:
            self.bg[i] = _bigrams(self.chunks[i]["text"])
        return self.bg[i]

    def search(self, q, k=5):
        out = []
        for i, sc in self.eng.search(q, self.n):
            dup = False
            for j, _ in out:
                A, B = self._g(i), self._g(j)
                ov = len(A & B) / max(1, min(len(A), len(B)))
                if ov >= self.a and float(self.v[i] @ self.v[j]) >= self.b:
                    dup = True
                    break
            if not dup:
                out.append((i, sc))
            if len(out) == k:
                break
        return out


class Window:
    """사용자 12-01 Hit@1 1번: 최종 Top-5가 정해진 뒤, 청크마다 원문에서 시작점을 앞뒤로 옮긴 창(500자)을 만들어
    그 질문에 쓴 리랭커로 채점하고 가장 높은 창으로 제출 문단을 바꾼다 (청크 경계에 걸린 근거를 살리려는 것).
    시작점은 줄바꿈·문장 끝에 맞춘다. 앞 순위 창과 글자가 0.6 이상 겹치면 원래 청크를 그대로 둔다.
    resort=True면 바꾼 창의 리랭커 점수로 Top-5 순서도 다시 매긴다. 새 창은 chunks 끝에 붙여 번호를 준다."""
    def __init__(self, eng, chunks, shifts, resort=False):
        self.eng, self.chunks, self.shifts, self.resort = eng, chunks, shifts, resort
        self.made = {}

    def _reranker(self):
        e = self.eng
        while e is not None:
            if isinstance(e, Pick):
                return e.last
            if isinstance(e, Rerank):
                return e
            e = getattr(e, "eng", None)

    def _window(self, c, shift):
        text, starts, titles, head, meta_out = SEC_TEXT[c["section"]]
        a = min(max(0, c["start"] + shift), max(0, len(text) - 50))
        if shift:
            b = max(text.rfind("\n", max(0, a - 80), a), text.rfind(". ", max(0, a - 80), a))
            a = b + (1 if text[b:b + 1] == "\n" else 2) if b != -1 else a
        key = (c["section"], a)
        if key not in self.made:
            body = strip_marks(text[a:a + 1000])
            if not body:
                return None
            self.made[key] = len(self.chunks)
            self.chunks.append({"id": len(self.chunks), "section": c["section"], "kind": c["kind"], "page": page_at(starts, a),
                                "title": next((h for p, h in reversed(titles) if p <= a), ""), "start": a,
                                "text": (head + body)[:500] if meta_out else body[:500], "search_text": head + body[:500], "window": True})
        return self.made[key]

    def search(self, q, k=5):
        top = self.eng.search(q, k)
        rr = self._reranker()
        out, grams = [], []
        for i, s in top:
            cand = [i] + [w for w in (self._window(self.chunks[i], d) for d in self.shifts) if w is not None and w != i]
            sc = rr._scores(q, cand)
            j = max(range(len(cand)), key=lambda n: sc[n])
            pick, best = cand[j], sc[j]
            g = _bigrams(self.chunks[pick]["text"])
            if pick != i and any(len(g & h) / max(1, min(len(g), len(h))) >= 0.6 for h in grams):
                pick, best = i, sc[0]
            grams.append(_bigrams(self.chunks[pick]["text"]))
            out.append((pick, best if self.resort else s))
        return sorted(out, key=lambda t: -t[1]) if self.resort else out


class LLMRerank:
    """사용자 12-01 Hit@1 2번: 최종 Top-5를 Haiku 5.5에게 보여 주고 순서를 다시 매기게 한다 (claude_headless.call).
    mode='order': 5개 전체 순서를 Haiku 순서로 · 'top1': Haiku가 고른 1개만 1위로 올리고 나머지는 원래 순서.
    결과는 cache/llm_rr.json에 (질문+문단) 해시로 저장. 정답은 보지 않는다."""
    SYSTEM = """당신은 보험 약관 검색 결과를 검토합니다. 질문과 약관 문단 5개가 주어집니다.
질문에 대한 답(조건·숫자·예외 포함)을 가장 직접적으로 담은 문단부터 순서를 매기세요.
- 질문 주제와 비슷하기만 한 문단보다, 답이 되는 문장이 실제로 들어 있는 문단이 앞입니다.
- 질문이 특정 특약을 가리키면(이름·줄임말·설명) 그 특약 문단을 앞에 둡니다.
- 같은 내용이 여러 문단에 있으면 더 완전하게(조건·예외까지) 담은 문단이 앞입니다.
order에 문단 번호(1~5)를 모두 한 번씩, 앞 순위부터 적으세요."""
    SCHEMA = {"type": "object", "additionalProperties": False, "required": ["order"],
              "properties": {"order": {"type": "array", "items": {"type": "integer"}}}}

    def __init__(self, eng, chunks, mode="order"):
        import hashlib
        self.eng, self.chunks, self.mode = eng, chunks, mode
        self.cp = HERE / "cache" / "llm_rr.json"
        self.cache = json.loads(self.cp.read_text(encoding="utf-8")) if self.cp.exists() else {}
        self.h = lambda t: hashlib.md5(t.encode()).hexdigest()
        self.cost = 0.0

    def _order(self, q, top):
        user = f"질문: {q}\n\n" + "\n\n".join(
            f"<문단 {n}> [{self.chunks[i]['section']} > {self.chunks[i]['title']}]\n{re.sub(r'^\[[^\]]*\]\s*', '', self.chunks[i]['text'])}"
            for n, (i, _) in enumerate(top, 1))
        key = self.h(self.SYSTEM + user)
        if key not in self.cache:
            sys.path.insert(0, str(HERE.parents[1]))
            import claude_headless as CH
            for _ in range(3):
                r = CH.call(self.SYSTEM, user, schema=self.SCHEMA, effort="low")
                self.cost += r.cost_usd
                o = (r.structured or {}).get("order", [])
                if sorted(o) == list(range(1, len(top) + 1)):
                    break
            else:
                o = list(range(1, len(top) + 1))
            fresh = json.loads(self.cp.read_text(encoding="utf-8")) if self.cp.exists() else {}
            fresh.update(self.cache); fresh[key] = o; self.cache = fresh
            self.cp.write_text(json.dumps(self.cache), encoding="utf-8")
        return self.cache[key]

    def search(self, q, k=5):
        top = self.eng.search(q, k)
        if len(top) < 2:
            return top
        o = self._order(q, top)
        if self.mode == "top1":
            first = top[o[0] - 1]
            return [first] + [t for t in top if t is not first]
        return [top[n - 1] for n in o]


# ---------------- 다양성 (MMR) ----------------
class MMR:
    """Maximal Marginal Relevance. 앞 단계 후보 n개에서 하나씩 고른다.
    고를 점수 = λ·관련도(앞 단계 점수를 0~1로) − (1−λ)·이미 고른 청크와의 최대 벡터 유사도.
    λ=1이면 앞 단계 순서 그대로, 낮을수록 서로 다른 청크를 섞는다."""
    def __init__(self, eng, chunks, vecs, lam, n=20):
        self.eng, self.chunks, self.v, self.lam, self.n = eng, chunks, vecs, lam, n

    def search(self, q, k=5):
        cand = self.eng.search(q, self.n)
        if not cand:
            return cand
        sc = [s for _, s in cand]
        hi, lo = max(sc), min(sc)
        rel = {i: (s - lo) / (hi - lo) if hi > lo else 1.0 for i, s in cand}
        left, out = [i for i, _ in cand], []
        while left and len(out) < k:
            def gain(i):
                sim = max((float(self.v[i] @ self.v[j]) for j, _ in out), default=0.0)
                return self.lam * rel[i] - (1 - self.lam) * sim
            best = max(left, key=gain)
            out.append((best, gain(best)))
            left.remove(best)
        return out


# ---------------- 채점 ----------------
def is_hit(item, chunk):
    if item.get("rider") and chunk["section"] != item["rider"]:
        return False
    return coverage(item["evidence"], chunk["text"][:500]) >= 0.7


def build(cfg):
    """설정 하나로 청크와 검색기를 조립한다. 반환: (chunks, 최종 검색기, 기본 검색기)."""
    chunks = make_chunks(cfg["chunk"], cfg.get("meta"), cfg.get("meta_out", False), cfg.get("merge", False),
                         cfg.get("table"), cfg.get("pages", "pages_clean.json"))
    base = eng = (Vec(chunks, cfg["model"], cfg.get("embed_raw", False)) if cfg["search"] == "vec"
                  else Hybrid(chunks, cfg) if cfg["search"] == "hybrid" else BM25(chunks))
    if cfg.get("synonym"):
        eng = Expand(eng)
    if cfg.get("rider"):
        eng = RiderFilter(eng, chunks, cfg["rider"], cfg.get("boost", 0.0), cfg.get("alias", False))
    if cfg.get("pick"):
        eng = Pick(eng, chunks, cfg)
    elif cfg.get("rerank"):
        eng = Rerank(eng, chunks, cfg)
    if cfg.get("rerank2") and not cfg.get("pick"):  # 사용자 12-01: 두 리랭커 섞기. 앞 리랭커 점수(0~1)와 두 번째 리랭커 점수를 (1-w2):w2로
        eng = Rerank(eng, chunks, {"rr_n": cfg.get("rr_n", 20), "w_rr": cfg["w_rr2"], "rerank": cfg["rerank2"]})
    if cfg.get("penalty"):
        eng = SectionPenalty(eng, chunks, ["약관 요약서"], cfg["penalty"], n=cfg.get("rr_n", 20))
    if cfg.get("region"):
        eng = Region(eng, chunks, cfg["region"], cfg.get("beta", 0.1), n=cfg.get("rr_n", 20))
    if cfg.get("dedup"):
        eng = Dedup(eng, chunks, base.vec.v, *cfg["dedup"], n=cfg.get("rr_n", 20))
    if cfg.get("window"):
        eng = Window(eng, chunks, cfg["window"], cfg.get("resort", False))
    if cfg.get("llm_rr"):
        eng = LLMRerank(eng, chunks, cfg["llm_rr"])
    if cfg.get("mmr"):
        eng = MMR(eng, chunks, base.vec.v, cfg["mmr"], n=cfg.get("rr_n", 20))
    return chunks, eng, base


def _region_of(eng):
    """엔진 사슬 안에 Region이 있으면 방금 질문의 1등 구역."""
    while eng is not None:
        if isinstance(eng, Region):
            return eng.last_region
        eng = getattr(eng, "eng", None)
    return ""


def run(name, split="dev"):
    cfg = CONFIGS[name]
    t = time.time()
    chunks, eng, _ = build(cfg)
    src = HERE / "evalset_stress.json" if split == "stress" else EVAL     # stress = 대회 스타일 새 질문 (사용자 12-01)
    items = [it for it in json.loads(src.read_text(encoding="utf-8")) if it["split"] == split]
    pages = json.loads((HERE / "pages_clean.json").read_text(encoding="utf-8"))
    rows = []
    for it in items:
        top = eng.search(it["question"])
        rank = next((r + 1 for r, (i, _) in enumerate(top) if is_hit(it, chunks[i])), None)
        exists = any(is_hit(it, c) for c in chunks if not c.get("window"))          # 정답 청크가 아예 있나 (없으면 파싱·청킹 탓)
        rows.append({"id": it["id"], "question": it["question"], "evidence": it["evidence"], "qtype": it["qtype"],
                     "kind": pages.get(str(it["page"]), {}).get("kind", "?"), "page": it["page"], "rider": it.get("rider"),
                     "rank": rank, "exists": exists,
                     "region": _region_of(eng),
                     "top": [{"page": chunks[i]["page"], "section": chunks[i]["section"], "title": chunks[i]["title"], "score": round(s, 2),
                              "text": chunks[i]["text"][:500], "hit": is_hit(it, chunks[i]),
                              "cov": round(coverage(it["evidence"], chunks[i]["text"][:500]), 2)} for i, s in top]})
    summ = summarize(rows)
    summ.update({"run": name, "desc": cfg["desc"], "split": split, "chunks": len(chunks), "sec": round(time.time() - t)})
    RUNS.mkdir(exist_ok=True)
    (RUNS / f"{name}{'' if split == 'dev' else '_' + split}.json").write_text(json.dumps({"summary": summ, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(RUNS / "log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(summ, ensure_ascii=False) + "\n")
    print(f"{name}{'' if split == 'dev' else ' [' + split + ']'}  MRR@5 {summ['mrr']:.3f}  Hit@1 {summ['hit1']:.3f}  Hit@5 {summ['hit5']:.3f}  "
          f"(청크 {len(chunks)}, 정답 청크 없음 {summ['no_chunk']}, Top-5 밖 {summ['missed']})  {cfg['desc']}")
    return rows, summ


def summarize(rows):
    def m(rs):
        n = len(rs)
        return {"n": n, "mrr": sum(1 / r["rank"] for r in rs if r["rank"]) / n,
                "hit1": sum(r["rank"] == 1 for r in rs) / n, "hit5": sum(r["rank"] is not None for r in rs) / n}
    s = m(rows)
    s["no_chunk"] = sum(not r["exists"] for r in rows)
    s["missed"] = sum(r["exists"] and not r["rank"] for r in rows)
    s["low"] = sum(bool(r["rank"]) and r["rank"] > 1 for r in rows)
    for key in ("qtype", "kind"):
        g = defaultdict(list)
        for r in rows:
            g[r[key]].append(r)
        s["by_" + key] = {k: m(v) for k, v in sorted(g.items())}
    return s


# ---------------- 비교 화면 ----------------
def view(a, b):
    A = json.loads((RUNS / f"{a}.json").read_text(encoding="utf-8"))
    B = json.loads((RUNS / f"{b}.json").read_text(encoding="utf-8"))
    e = html.escape
    sa, sb = A["summary"], B["summary"]

    def score_tbl(key, title):
        ks = sorted(set(sa[key]) | set(sb[key]))
        trs = "".join(f"<tr><td>{k}</td><td>{sa[key][k]['n']}</td><td>{sa[key][k]['mrr']:.3f}</td><td>{sb[key][k]['mrr']:.3f}</td>"
                      f"<td class={cls(sb[key][k]['mrr'] - sa[key][k]['mrr'])}>{sb[key][k]['mrr'] - sa[key][k]['mrr']:+.3f}</td></tr>"
                      for k in ks)
        return f"<div><h3>{title}</h3><table><tr><th></th><th>문항</th><th>{a}</th><th>{b}</th><th>차이</th></tr>{trs}</table></div>"

    def cls(d):
        return "up" if d > 0.0005 else "down" if d < -0.0005 else ""

    def rank_txt(r):
        return f"{r}위" if r else "Top-5 밖"

    def top_html(row):
        return "".join(f'<div class="hitbox {"ok" if t["hit"] else ""}"><div class=meta>{i + 1}위 · {t["page"]}쪽 · {e(t["section"])} · '
                       f'근거 겹침 {t["cov"]:.0%}{" · 정답" if t["hit"] else ""}</div><pre>{e(t["text"])}</pre></div>'
                       for i, t in enumerate(row["top"]))

    cards = []
    for ra, rb in zip(A["rows"], B["rows"]):
        va = 1 / ra["rank"] if ra["rank"] else 0
        vb = 1 / rb["rank"] if rb["rank"] else 0
        change = "up" if vb > va else "down" if vb < va else ("same_hit" if ra["rank"] == 1 else "same_miss")
        reason = "" if rb["rank"] == 1 else (" · 정답 청크가 아예 없음(파싱·청킹)" if not rb["exists"] else
                                             " · 정답 청크는 있는데 Top-5 밖(검색)" if not rb["rank"] else " · 5위 안이지만 1위 아님(순위)")
        cards.append(
            f'<details class="q {change}" data-c="{change}" data-k="{e(ra["kind"])}" data-t="{e(ra["qtype"])}">'
            f'<summary><b>{ra["id"]}</b> <span class=tag>{e(ra["qtype"])}</span> <span class=tag>{e(ra["kind"])} {ra["page"]}쪽</span>'
            f'{" <span class=tag>특약 지정: " + e(ra["rider"]) + "</span>" if ra["rider"] else ""} '
            f'{e(ra["question"])} <span class="rk {change}">{a} {rank_txt(ra["rank"])} → {b} {rank_txt(rb["rank"])}</span></summary>'
            f'<div class=ev><b>정답 근거</b> ({ra["page"]}쪽): {e(ra["evidence"])}<span class=mut>{reason}</span></div>'
            f'<div class=two><div><h4>{a}</h4>{top_html(ra)}</div><div><h4>{b}</h4>{top_html(rb)}</div></div></details>')

    counts = defaultdict(int)
    for c in cards:
        counts[c.split('data-c="')[1].split('"')[0]] += 1
    page = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{a} vs {b}</title><style>
:root{{--bg:#fafaf8;--fg:#1d1d1b;--card:#fff;--line:#dedcd5;--mut:#77756e;--acc:#2f5fd0;--up:#1f7a4d;--down:#b5432a;--ok:#e6f4ea}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1b1b1a;--fg:#e8e6e1;--card:#252523;--line:#3a3936;--mut:#9c9a93;--acc:#7da2ff;--up:#5fc48f;--down:#f08a6c;--ok:#1d3326}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 system-ui,"Malgun Gothic",sans-serif}}
main{{max-width:1300px;margin:0 auto;padding:16px}} h1{{font-size:19px;margin:4px 0}} h3{{font-size:14px;margin:12px 0 6px}} h4{{margin:6px 0}}
.mut,.note{{color:var(--mut)}} .big{{display:flex;flex-wrap:wrap;gap:10px;margin:10px 0}}
.stat{{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 14px}} .stat b{{font-size:18px}}
.tbls{{display:flex;flex-wrap:wrap;gap:20px}} table{{border-collapse:collapse;background:var(--card);border:1px solid var(--line)}}
td,th{{padding:4px 10px;border-bottom:1px solid var(--line);text-align:right}} td:first-child{{text-align:left}} th{{color:var(--mut);font-weight:500}}
.up{{color:var(--up)}} .down{{color:var(--down)}}
.filters{{position:sticky;top:0;background:var(--bg);padding:8px 0;margin-top:14px;border-bottom:1px solid var(--line);z-index:1}}
.filters button{{font:inherit;padding:4px 10px;margin:0 6px 6px 0;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:6px;cursor:pointer}}
.filters button.on{{border-color:var(--acc);color:var(--acc);font-weight:600}}
details.q{{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:8px 0;padding:8px 12px}}
summary{{cursor:pointer}} .tag{{font-size:12px;border:1px solid var(--line);border-radius:4px;padding:0 5px;color:var(--mut)}}
.rk{{font-weight:600;margin-left:6px}} .ev{{margin:8px 0;padding:8px;border-left:3px solid var(--acc);background:var(--bg)}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:12px}} .hitbox{{border:1px solid var(--line);border-radius:6px;margin-bottom:6px}}
.hitbox.ok{{background:var(--ok);border-color:var(--up)}} .meta{{font-size:12px;color:var(--mut);padding:4px 8px}}
pre{{margin:0;padding:4px 8px 8px;white-space:pre-wrap;word-break:break-all;font:12px/1.5 ui-monospace,Consolas,monospace;max-height:180px;overflow:auto}}
@media (max-width:760px){{.two{{grid-template-columns:1fr}}}}
</style></head><body><main>
<h1>{a} vs {b} — 문항별 비교 (dev {sa['n']}문항)</h1>
<p class=note>{a}: {e(sa['desc'])}<br>{b}: {e(sb['desc'])}</p>
<div class=big>
<div class=stat>MRR@5<br><b>{sa['mrr']:.3f} → {sb['mrr']:.3f}</b></div>
<div class=stat>Hit@1<br><b>{sa['hit1']:.3f} → {sb['hit1']:.3f}</b></div>
<div class=stat>Hit@5<br><b>{sa['hit5']:.3f} → {sb['hit5']:.3f}</b></div>
<div class=stat>{b}에서 틀린 이유<br>정답 청크 없음 {sb['no_chunk']} · Top-5 밖 {sb['missed']} · 1위 아님 {sb['low']}</div></div>
<div class=tbls>{score_tbl('by_kind', '근거 쪽 종류별 MRR@5')}{score_tbl('by_qtype', '질문 유형별 MRR@5')}</div>
<div class=filters>
<button data-f="change" class=on>바뀐 문항 ({counts['up'] + counts['down']})</button>
<button data-f="up">좋아짐 ({counts['up']})</button><button data-f="down">나빠짐 ({counts['down']})</button>
<button data-f="same_miss">둘 다 1위 아님 ({counts['same_miss']})</button><button data-f="same_hit">둘 다 1위 ({counts['same_hit']})</button>
<button data-f="all">전체</button></div>
{"".join(cards)}
</main><script>
const show=f=>document.querySelectorAll('details.q').forEach(d=>{{const c=d.dataset.c;
 d.hidden=!(f==='all'||c===f||(f==='change'&&(c==='up'||c==='down')));}});
document.querySelectorAll('.filters button').forEach(b=>b.onclick=()=>{{
 document.querySelectorAll('.filters button').forEach(x=>x.classList.toggle('on',x===b));show(b.dataset.f);}});
show('change');
</script></body></html>"""
    out = RUNS / f"{a}_vs_{b}.html"
    out.write_text(page, encoding="utf-8")
    print(out)

def view_multi(names, out_name):
    """설정 여러 개를 문항별로 나란히. 첫 설정이 기준이고, 나머지는 기준 대비 좋아짐/나빠짐으로 색칠."""
    R = [json.loads((RUNS / f"{n}.json").read_text(encoding="utf-8")) for n in names]
    S = [r["summary"] for r in R]
    e = html.escape
    v = lambda k: 1 / k if k else 0
    rank_txt = lambda r: f"{r}위" if r else "밖"

    def cls(d):
        return "up" if d > 0.0005 else "down" if d < -0.0005 else ""

    def tbl(key, title):
        ks = sorted(set().union(*[s[key] for s in S]))
        head = "".join(f"<th>{n}</th>" for n in names)
        trs = "".join(f"<tr><td>{k}</td><td>{S[0][key][k]['n']}</td>" + "".join(
            f"<td class={cls(s[key][k]['mrr'] - S[0][key][k]['mrr']) if i else ''}>{s[key][k]['mrr']:.3f}</td>" for i, s in enumerate(S))
            + "</tr>" for k in ks)
        return f"<div><h3>{title}</h3><table><tr><th></th><th>문항</th>{head}</tr>{trs}</table></div>"

    def top_html(row):
        return "".join(f'<div class="hitbox {"ok" if t["hit"] else ""}"><div class=meta>{i + 1}위 · {t["page"]}쪽 · {e(t["section"])}'
                       f'{" · 정답" if t["hit"] else ""}</div><pre>{e(t["text"])}</pre></div>' for i, t in enumerate(row["top"]))

    stats = "".join(f'<tr><td><b>{n}</b></td><td class=l>{e(s["desc"])}</td>' + "".join(
        f'<td class={cls(s[m] - S[0][m]) if i else ""}>{s[m]:.3f}</td>' for m in ("mrr", "hit1", "hit5"))
        + f'<td>{s["no_chunk"]} · {s["missed"]} · {s["low"]}</td></tr>' for i, (n, s) in enumerate(zip(names, S)))
    cards, cnt = [], defaultdict(int)
    for rows in zip(*[r["rows"] for r in R]):
        r0 = rows[0]
        diff = any(v(x["rank"]) != v(r0["rank"]) for x in rows[1:])
        last = v(rows[-1]["rank"]) - v(r0["rank"])
        tags = ["diff"] if diff else ["same"]
        tags += ["up"] if last > 0 else ["down"] if last < 0 else []
        for t in tags:
            cnt[t] += 1
        ranks = " → ".join(f'<span class="{cls(v(x["rank"]) - v(r0["rank"])) if i else ""}">{n} {rank_txt(x["rank"])}</span>'
                           for i, (n, x) in enumerate(zip(names, rows)))
        cols = "".join(f"<div><h4>{n} · {rank_txt(x['rank'])}</h4>{top_html(x)}</div>" for n, x in zip(names, rows))
        cards.append(f'<details class=q data-t="{" ".join(tags)}"><summary><b>{r0["id"]}</b> <span class=tag>{e(r0["qtype"])}</span> '
                     f'<span class=tag>{e(r0["kind"])} {r0["page"]}쪽</span> {e(r0["question"])}<div class=rk>{ranks}</div></summary>'
                     f'<div class=ev><b>정답 근거</b> ({r0["page"]}쪽): {e(r0["evidence"])}</div>'
                     f'<div class=cols style="grid-template-columns:repeat({len(names)},minmax(260px,1fr))">{cols}</div></details>')
    page = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{" vs ".join(names)}</title><style>
:root{{--bg:#fafaf8;--fg:#1d1d1b;--card:#fff;--line:#dedcd5;--mut:#77756e;--acc:#2f5fd0;--up:#1f7a4d;--down:#b5432a;--ok:#e6f4ea}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1b1b1a;--fg:#e8e6e1;--card:#252523;--line:#3a3936;--mut:#9c9a93;--acc:#7da2ff;--up:#5fc48f;--down:#f08a6c;--ok:#1d3326}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 system-ui,"Malgun Gothic",sans-serif}}
main{{max-width:1600px;margin:0 auto;padding:16px}} h1{{font-size:19px;margin:4px 0}} h3{{font-size:14px;margin:12px 0 6px}} h4{{margin:6px 0}}
.wrap{{overflow-x:auto}} table{{border-collapse:collapse;background:var(--card);border:1px solid var(--line)}}
td,th{{padding:4px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}} td:first-child,td.l{{text-align:left}} td.l{{white-space:normal;min-width:240px}}
th{{color:var(--mut);font-weight:500}} .up{{color:var(--up);font-weight:600}} .down{{color:var(--down);font-weight:600}}
.tbls{{display:flex;flex-wrap:wrap;gap:20px}} .mut{{color:var(--mut)}}
.filters{{position:sticky;top:0;background:var(--bg);padding:8px 0;margin-top:14px;border-bottom:1px solid var(--line);z-index:1}}
.filters button{{font:inherit;padding:4px 10px;margin:0 6px 6px 0;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:6px;cursor:pointer}}
.filters button.on{{border-color:var(--acc);color:var(--acc);font-weight:600}}
details.q{{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:8px 0;padding:8px 12px}}
summary{{cursor:pointer}} .tag{{font-size:12px;border:1px solid var(--line);border-radius:4px;padding:0 5px;color:var(--mut)}}
.rk{{margin-top:4px;font-size:13px}} .ev{{margin:8px 0;padding:8px;border-left:3px solid var(--acc);background:var(--bg)}}
.cols{{display:grid;gap:10px;overflow-x:auto}} .hitbox{{border:1px solid var(--line);border-radius:6px;margin-bottom:6px}}
.hitbox.ok{{background:var(--ok);border-color:var(--up)}} .meta{{font-size:12px;color:var(--mut);padding:4px 8px}}
pre{{margin:0;padding:4px 8px 8px;white-space:pre-wrap;word-break:break-all;font:12px/1.5 ui-monospace,Consolas,monospace;max-height:160px;overflow:auto}}
</style></head><body><main>
<h1>설정 {len(names)}개 문항별 비교 (dev {S[0]['n']}문항, 기준 {names[0]})</h1>
<p class=mut>색: 기준({names[0]})보다 좋아지면 초록, 나빠지면 빨강. 틀린 이유 = 정답 청크 없음 · Top-5 밖 · 1위 아님.</p>
<div class=wrap><table><tr><th></th><th>설정</th><th>MRR@5</th><th>Hit@1</th><th>Hit@5</th><th>틀린 이유</th></tr>{stats}</table></div>
<div class=tbls>{tbl('by_qtype', '질문 유형별 MRR@5')}{tbl('by_kind', '근거 쪽 종류별 MRR@5')}</div>
<div class=filters>
<button data-f="diff" class=on>순위가 하나라도 다른 문항 ({cnt['diff']})</button>
<button data-f="up">{names[-1]}이 {names[0]}보다 좋아짐 ({cnt['up']})</button>
<button data-f="down">{names[-1]}이 {names[0]}보다 나빠짐 ({cnt['down']})</button>
<button data-f="same">모두 같음 ({cnt['same']})</button><button data-f="all">전체</button></div>
{"".join(cards)}
</main><script>
const show=f=>document.querySelectorAll('details.q').forEach(d=>{{d.hidden=!(f==='all'||d.dataset.t.split(' ').includes(f));}});
document.querySelectorAll('.filters button').forEach(b=>b.onclick=()=>{{
 document.querySelectorAll('.filters button').forEach(x=>x.classList.toggle('on',x===b));show(b.dataset.f);}});
show('diff');
</script></body></html>"""
    out = RUNS / out_name
    out.write_text(page, encoding="utf-8")
    print(out)


# ---------------- 제출 ----------------
TEMPLATE = EVAL.parent / "submission_template.json"
SUBS = HERE / "submissions"


def validate(path, n=250, k=5, max_chars=500, max_bytes=3 * 1024 * 1024):
    """대회 형식: id q001~q250 · 중복 없음 · contexts 5개 · 빈 문자열 없음 · 500자 이하 · 3MB 이하."""
    errs, size = [], path.stat().st_size
    if size > max_bytes:
        errs.append(f"파일 크기 {size:,}B > 3MB")
    res = json.loads(path.read_text(encoding="utf-8")).get("results", [])
    ids = [r.get("id") for r in res]
    if len(ids) != len(set(ids)):
        errs.append("중복 id")
    if set(ids) != {f"q{i:03d}" for i in range(1, n + 1)}:
        errs.append("id가 q001~q250과 다름")
    for r in res:
        c = r.get("contexts")
        if not isinstance(c, list) or len(c) != k:
            errs.append(f"{r.get('id')}: contexts {len(c) if isinstance(c, list) else '?'}개")
        elif any(not isinstance(x, str) or not x.strip() or len(x) > max_chars for x in c):
            errs.append(f"{r.get('id')}: 빈 문자열이거나 500자 초과")
    return errs, size


def submit(name):
    """대회 질문 250개에 설정 name을 돌려 submissions/<name>.json을 만들고 형식을 검사한다.
    필터 등으로 5개가 안 되면 기본 검색기(하이브리드) 다음 순위로 채운다."""
    cfg = CONFIGS[name]
    t = time.time()
    chunks, eng, base = build(cfg)
    tpl = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    short = 0
    for r in tpl["results"]:
        top = [i for i, _ in eng.search(r["question"])]
        if len(top) < 5:
            short += 1
            top += [i for i, _ in base.search(r["question"], 20) if i not in top][:5 - len(top)]
        r["contexts"] = [chunks[i]["text"][:500] for i in top]
        r["pages"] = [chunks[i]["page"] for i in top]
    SUBS.mkdir(exist_ok=True)
    out = SUBS / f"{name}.json"
    out.write_text(json.dumps({"results": [{k: r[k] for k in ("id", "question", "contexts")} for r in tpl["results"]]},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    (SUBS / f"{name}_pages.json").write_text(json.dumps({r["id"]: r["pages"] for r in tpl["results"]}), encoding="utf-8")
    errs, size = validate(out)
    print(f"{name} 제출 파일 {out} ({size:,}B, {round(time.time() - t)}초, 5개 미만이라 채운 질문 {short}) "
          + ("형식 통과" if not errs else f"형식 오류: {errs[:5]}"))


if __name__ == "__main__":
    if "--submit" in sys.argv:
        for n in [a for a in sys.argv[1:] if not a.startswith("--")]:
            submit(n)
        sys.exit()
    names = [a for a in sys.argv[1:] if not a.startswith("--")]
    split = "holdout" if "--holdout" in sys.argv else "stress" if "--stress" in sys.argv else "dev"
    for n in names:
        run(n, split)
    if "--view" in sys.argv and len(names) == 2:
        view(*names)
