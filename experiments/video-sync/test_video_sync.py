"""1·2단계 실험 스크립트 테스트.  실행: python -m unittest -v (이 폴더에서)"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest

import numpy as np

import align_records as align
import detect_pitches as detect
import evaluate_detection as evaluate
import make_synthetic
import media


def records_at(times: list[float]) -> list[align.PitchRecord]:
    return [align.PitchRecord(row={'pitch_id': f'p{i}'}, event_seq=i, time_s=t) for i, t in enumerate(times)]


def candidates_at(times: list[float], scores: list[float] | None = None) -> list[align.CandidatePoint]:
    scores = scores or [10.0] * len(times)
    return [align.CandidatePoint(video='v.mp4', video_time_s=t, time_s=t, score=s) for t, s in zip(times, scores)]


class MatchInOrderTest(unittest.TestCase):
    def test_pairs_each_record_with_pitch_lag_seconds_before(self):
        # 투구 0, 20, 40초 · 기록은 각각 3초 뒤
        pairs = align.match_in_order(np.array([3.0, 23.0, 43.0]), np.array([0.0, 20.0, 40.0]), 0.0, 10.0, 3.0)
        self.assertEqual(pairs, [(0, 0), (1, 1), (2, 2)])

    def test_never_crosses_order(self):
        # 기록 두 개가 같은 후보 하나만 볼 수 있으면 하나만 짝짓는다
        pairs = align.match_in_order(np.array([5.0, 6.0]), np.array([2.0]), 0.0, 10.0, 3.0)
        self.assertEqual(len(pairs), 1)

    def test_prefers_usual_lag_when_counts_tie(self):
        # 투구(0초) 뒤 공 돌려주기 소리(4초): 기록 3초 → 늘 늦는 만큼 3초에 맞는 0초를 고른다
        pairs = align.match_in_order(np.array([3.0]), np.array([0.0, 4.0]), -2.0, 20.0, 3.0)
        self.assertEqual(pairs, [(0, 0)])


class AlignTest(unittest.TestCase):
    def test_finds_clock_offset_with_decoys_and_missing_pitch(self):
        rng = np.random.default_rng(3)
        pitches = np.cumsum(rng.uniform(12, 25, size=30))
        offset = 37.0  # 기록 휴대폰 시계가 37초 빠름
        records = pitches + offset + rng.uniform(2, 5, size=30)
        decoys = pitches[::3] + 4.5  # 공 돌려주기 소리
        heard = np.delete(pitches, [7, 19])  # 두 공은 소리를 놓침
        candidate_times = np.sort(np.concatenate([heard, decoys]))
        result = align.align(records_at(list(records)), candidates_at(list(candidate_times)))
        correct = sum(abs(candidate_times[j] - pitches[i]) < 0.01 for i, j in result.pairs)
        self.assertGreaterEqual(correct, 27)
        self.assertAlmostEqual(result.usual_lag_s, offset + 3.5, delta=2.5)

    def test_empty_input_is_reported(self):
        with self.assertRaises(ValueError):
            align.align([], candidates_at([1.0]))


class RecordStatusTest(unittest.TestCase):
    def test_outside_video_when_no_span_covers_throw_time(self):
        record = records_at([100.0])[0]
        spans = [align.VideoSpan('v.mp4', 0.0, 50.0)]
        self.assertEqual(align.record_status(record, False, spans, 5.0), align.STATUS_OUTSIDE)
        self.assertEqual(align.record_status(record, False, [align.VideoSpan('v.mp4', 60.0, 120.0)], 5.0), align.STATUS_MISSED)
        self.assertEqual(align.record_status(record, True, spans, 5.0), align.STATUS_MATCHED)


class ChooseGameTest(unittest.TestCase):
    def test_requires_game_id_when_several_games(self):
        rows = [{'game_id': 'a', 'game_date': '2026-12-01'}, {'game_id': 'b', 'game_date': '2026-12-02'}]
        with self.assertRaises(ValueError):
            align.choose_game(rows, None)
        self.assertEqual(align.choose_game(rows, 'b'), 'b')
        self.assertEqual(align.choose_game(rows[:1], None), 'a')


class DetectTest(unittest.TestCase):
    def test_finds_pops_in_noise(self):
        rng = np.random.default_rng(5)
        seconds = 60
        sound = np.convolve(rng.normal(size=seconds * media.AUDIO_SAMPLE_RATE), np.ones(40) / 40, mode='same') * 0.5
        pop_times = [5.0, 17.3, 31.0, 48.2]
        for t in pop_times:
            pop = make_synthetic.pop_sound(rng, 0.6)
            start = int(t * media.AUDIO_SAMPLE_RATE)
            sound[start:start + pop.size] += pop
        found = [c.video_time_s for c in detect.detect_pitch_candidates(sound.astype(np.float32))]
        for t in pop_times:
            self.assertTrue(any(abs(f - t) < 0.05 for f in found), f'{t}초 미트 소리를 못 찾음: {found}')
        self.assertLessEqual(len(found), len(pop_times) + 1)

    def test_too_short_sound_has_no_candidates(self):
        self.assertEqual(detect.detect_pitch_candidates(np.zeros(100, dtype=np.float32)), [])


class EvaluateTest(unittest.TestCase):
    def test_counts_hits_and_divides_safely(self):
        result = evaluate.score_detection({'a': [1.0, 5.0]}, {'a': [1.1, 9.0]}, 0.3)
        self.assertEqual((result.hits, result.recall, result.precision), (1, 0.5, 0.5))
        self.assertEqual(result.missed, [('a', 5.0)])
        self.assertEqual(result.extra, [('a', 9.0)])
        empty = evaluate.score_detection({}, {}, 0.3)
        self.assertIsNone(empty.recall)  # 정답 0개는 0%가 아니라 '계산할 수 없음'
        self.assertIsNone(empty.precision)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg가 없음')
class EndToEndTest(unittest.TestCase):
    """가짜 경기 영상 → 1단계 → 2단계가 정답과 얼마나 맞는지."""

    def test_synthetic_game(self):
        folder = tempfile.mkdtemp()
        try:
            make_synthetic.make(folder, seed=1)
            path = lambda name: os.path.join(folder, name)  # noqa: E731
            detect.main([path('clip1.mp4'), path('clip2.mp4'), '-o', path('candidates.csv'), '--videos-out', path('videos.csv')])
            align.main([path('candidates.csv'), path('pitches.csv'), '--videos', path('videos.csv'), '-o', path('matches.csv')])

            expected = {row['pitch_id']: row for row in align.read_csv(path('expected.csv'))}
            matches = align.read_csv(path('matches.csv'))
            in_video = [m for m in matches if expected[m['pitch_id']]['video']]
            correct = [
                m for m in in_video
                if m['status'] == align.STATUS_MATCHED
                and os.path.basename(m['video']) == expected[m['pitch_id']]['video']
                and abs(float(m['video_time_s']) - float(expected[m['pitch_id']]['video_time_s'])) < 0.3
            ]
            wrong_unflagged = [
                m for m in in_video
                if m['status'] == align.STATUS_MATCHED and m not in correct and m['check'] != align.CHECK_MARK
            ]
            outside = [m for m in matches if not expected[m['pitch_id']]['video']]
            self.assertGreaterEqual(len(correct) / len(in_video), 0.9)
            self.assertEqual(wrong_unflagged, [])  # 틀린 짝은 모두 '확인'으로 표시돼야 한다
            self.assertTrue(all(m['status'] == align.STATUS_OUTSIDE for m in outside))
        finally:
            shutil.rmtree(folder)


if __name__ == '__main__':
    unittest.main()
