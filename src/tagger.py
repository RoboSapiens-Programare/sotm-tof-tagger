from typing import Optional

import cv2

DEFAULT_FPS = 120.0
DISPLAY_W, DISPLAY_H = 960, 540
CACHE_FRAMES = 300
FRAMES_BEHIND = 100


def parse_fps(text: str) -> Optional[float]:
    try:
        fps = float(text.replace(",", "."))
    except ValueError:
        return None
    return fps if 0 < fps < 1e6 else None


class FrameStore:

    def __init__(self, path):
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise IOError(f"Cannot open video: {path}")
        self.total = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if self.total <= 0 or w <= 0 or h <= 0:
            raise IOError("Video has no readable frames")
        scale = min(DISPLAY_W / w, DISPLAY_H / h)
        self.size = (int(w * scale), int(h * scale))
        self.cache = {}

    def get(self, idx):
        idx = max(0, min(idx, self.total - 1))
        if idx not in self.cache:
            self.load_window(idx)
        if not self.cache:
            return None
        idx = min(idx, max(self.cache))
        return idx, cv2.imdecode(self.cache[idx], cv2.IMREAD_COLOR)

    def load_window(self, idx):
        start = max(0, idx - FRAMES_BEHIND)
        end = min(self.total, start + CACHE_FRAMES)
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, start)
        self.cache = {}
        for i in range(start, end):
            ok, frame = self.cap.read()
            if not ok:
                self.total = i
                break
            small = cv2.resize(frame, self.size, interpolation=cv2.INTER_AREA)
            self.cache[i] = cv2.imencode(".jpg", small)[1]

    def release(self):
        self.cap.release()