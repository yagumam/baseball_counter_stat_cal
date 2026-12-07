"""영상 파일 읽기 (ffmpeg·ffprobe 사용) 와 시각 다루기.

1단계(투구 찾기)와 2단계(기록과 맞추기)가 함께 쓴다.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone

import numpy as np

AUDIO_SAMPLE_RATE = 16000  # 미트 소리·타격음(수 kHz)을 담기에 충분하고 계산이 가볍다
PCM_INT16_FULL_SCALE = 32768.0


def read_audio(video_path: str) -> np.ndarray:
    """영상의 소리를 모노 16 kHz float(-1~1) 배열로 꺼낸다."""
    command = [
        'ffmpeg', '-v', 'error', '-i', video_path,
        '-vn', '-ac', '1', '-ar', str(AUDIO_SAMPLE_RATE), '-f', 's16le', '-',
    ]
    result = subprocess.run(command, capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f'{video_path}: 소리를 읽지 못했습니다.\n{result.stderr.decode(errors="replace")}')
    samples = np.frombuffer(result.stdout, dtype=np.int16).astype(np.float32) / PCM_INT16_FULL_SCALE
    if samples.size == 0:
        raise ValueError(f'{video_path}: 소리가 없는 영상입니다. 1단계는 소리로 투구를 찾습니다.')
    return samples


def probe(video_path: str) -> dict:
    command = ['ffprobe', '-v', 'error', '-print_format', 'json', '-show_format', video_path]
    result = subprocess.run(command, capture_output=True, check=False, text=True)
    if result.returncode != 0:
        raise RuntimeError(f'{video_path}: 영상 정보를 읽지 못했습니다.\n{result.stderr}')
    return json.loads(result.stdout)['format']


def video_duration_s(info: dict) -> float:
    return float(info['duration'])


# 아이폰은 시간대가 붙은 이 태그를 따로 남긴다. 있으면 먼저 쓴다.
APPLE_CREATION_TAG = 'com.apple.quicktime.creationdate'
CREATION_TAG = 'creation_time'


def recorded_time_tag(info: dict) -> datetime | None:
    """영상 정보에 적힌 촬영 시각 (UTC). 없으면 None."""
    tags = {key.lower(): value for key, value in info.get('tags', {}).items()}
    for key in (APPLE_CREATION_TAG, CREATION_TAG):
        if key in tags:
            return parse_time(tags[key])
    return None


def video_start_time(info: dict, tag_is_end: bool) -> datetime | None:
    """영상 첫 장면의 시각.

    휴대폰에 따라 촬영 시각 태그가 '녹화 시작'이 아니라 '녹화 끝' 시각인 경우가 있다.
    그런 기기면 tag_is_end=True로 영상 길이만큼 앞으로 당긴다.
    """
    tagged = recorded_time_tag(info)
    if tagged is None:
        return None
    if tag_is_end:
        return tagged - timedelta(seconds=video_duration_s(info))
    return tagged


def parse_time(text: str) -> datetime:
    """ISO 8601 시각을 UTC로 읽는다. 시간대가 없으면 UTC로 본다."""
    value = text.strip().replace('Z', '+00:00')
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_time(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def to_epoch_s(moment: datetime) -> float:
    return moment.timestamp()


def from_epoch_s(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, tz=timezone.utc)
