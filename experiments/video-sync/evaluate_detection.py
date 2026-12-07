"""1단계 채점: 손으로 표시한 정답 투구 시각과 1단계 후보를 비교한다.

정답 파일(truth.csv) 열: video, video_time_s  (영상 파일 이름과, 공이 미트에 들어가거나 맞은 순간의 초)
동영상 플레이어에서 한 경기만 직접 표시해 만든다.

사용법:
  python evaluate_detection.py candidates.csv truth.csv [--tolerance 0.3]
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import defaultdict
from dataclasses import dataclass

DEFAULT_TOLERANCE_S = 0.3  # 이만큼 안에 후보가 있으면 맞힌 것으로 본다


@dataclass(frozen=True)
class DetectionScore:
    truth_count: int
    candidate_count: int
    hits: int
    missed: list[tuple[str, float]]  # 놓친 정답 (영상, 초)
    extra: list[tuple[str, float]]  # 정답에 없는 후보

    @property
    def recall(self) -> float | None:
        """정답 중 몇 %를 찾았나. 정답이 0개면 계산할 수 없음(None)."""
        return self.hits / self.truth_count if self.truth_count else None

    @property
    def precision(self) -> float | None:
        """후보 중 몇 %가 진짜 투구였나. 후보가 0개면 계산할 수 없음(None)."""
        return self.hits / self.candidate_count if self.candidate_count else None


def times_by_video(path: str) -> dict[str, list[float]]:
    grouped: dict[str, list[float]] = defaultdict(list)
    with open(path, newline='', encoding='utf-8') as file:
        for row in csv.DictReader(file):
            # 후보에는 경로가, 정답에는 파일 이름만 있을 수 있어 파일 이름으로 비교한다
            grouped[os.path.basename(row['video'])].append(float(row['video_time_s']))
    return {video: sorted(times) for video, times in grouped.items()}


def score_detection(truth: dict[str, list[float]], candidates: dict[str, list[float]],
                    tolerance_s: float = DEFAULT_TOLERANCE_S) -> DetectionScore:
    """정답 하나에 후보 하나만 짝짓는다 (가까운 순서로)."""
    hits = 0
    missed, extra = [], []
    for video in sorted(set(truth) | set(candidates)):
        unused = list(candidates.get(video, []))
        for truth_time in truth.get(video, []):
            nearest = min(unused, key=lambda t: abs(t - truth_time), default=None)
            if nearest is not None and abs(nearest - truth_time) <= tolerance_s:
                hits += 1
                unused.remove(nearest)
            else:
                missed.append((video, truth_time))
        extra.extend((video, t) for t in unused)
    return DetectionScore(
        truth_count=sum(len(times) for times in truth.values()),
        candidate_count=sum(len(times) for times in candidates.values()),
        hits=hits, missed=missed, extra=extra,
    )


def percent(value: float | None, reason: str) -> str:
    return f'{value:.0%}' if value is not None else f'- ({reason})'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='1단계 후보를 손으로 표시한 정답과 비교한다.')
    parser.add_argument('candidates', help='1단계 결과 (candidates.csv)')
    parser.add_argument('truth', help='정답 (video, video_time_s 열)')
    parser.add_argument('--tolerance', type=float, default=DEFAULT_TOLERANCE_S, help=f'허용 오차 초 (기본 {DEFAULT_TOLERANCE_S})')
    args = parser.parse_args(argv)

    result = score_detection(times_by_video(args.truth), times_by_video(args.candidates), args.tolerance)
    print(f'정답 {result.truth_count}개, 후보 {result.candidate_count}개, 맞힘 {result.hits}개')
    print(f'찾은 비율(정답 중 찾은 것) = 맞힘 ÷ 정답 = {result.hits} ÷ {result.truth_count} = {percent(result.recall, "정답이 0개")}')
    print(f'정확한 비율(후보 중 진짜) = 맞힘 ÷ 후보 = {result.hits} ÷ {result.candidate_count} = {percent(result.precision, "후보가 0개")}')
    for video, t in result.missed:
        print(f'  놓침: {video} {t:.2f}초')
    for video, t in result.extra:
        print(f'  더 잡음: {video} {t:.2f}초')
    return 0


if __name__ == '__main__':
    sys.exit(main())
