# SPDX-License-Identifier: GPL-3.0-only
"""Find roster cards and verify the board after each drag."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from hashlib import sha256
from itertools import combinations
import time
from urllib.error import HTTPError

import cv2
import numpy as np


from .mainline_guides import family_by_sprite



PORTRAIT_ROWS = (slice(692, 728), slice(771, 807))
PAGES = 28
SCROLL_SETTLE_SECONDS = 7
LEFT = ((108, 703), (319, 703))
# Leave several full cards visible on both pages, including at a partial-column offset.
RIGHT = ((257, 703), (151, 703))
PLANNER = "https://jeremycanlas.github.io"
SPRITE_LIMIT = 300_000
PORTRAIT_CACHE_SIZE = 512
ROSTER_QUERY_LIMIT = 32
RECOGNITION_ATTEMPTS = 3


@dataclass(frozen=True)
class Card:
    family: str
    point: tuple[int, int]
    selected: bool


class FormationError(Exception):
    pass


class UnrecognizedUnits(FormationError):
    def __init__(self, families):
        super().__init__("布阵时未能认出全部目标塔塔，请查看未识别列表。")
        self.families = set(families)


class RosterChanged(UnrecognizedUnits):
    """A live card contradicts the roster used to select this lineup."""


class DragNotApplied(FormationError):
    def __init__(self, message, frame, scene):
        super().__init__(message)
        self.frame, self.scene = frame, scene


@dataclass
class RosterPage:
    strips: tuple[np.ndarray, ...]
    cards: dict[str, tuple[Card, np.ndarray]]


@dataclass
class RosterCache:
    first: np.ndarray | None = None
    families: set[str] = field(default_factory=set)
    missing_by_query: dict = field(default_factory=dict)
    pages: list[RosterPage] = field(default_factory=list)

    def reset(self):
        self.first = None
        self.families.clear()
        self.missing_by_query.clear()
        self.pages.clear()


class Portraits:
    def __init__(self, cache_dir=None):
        self.sift = cv2.SIFT_create(contrastThreshold=.019)
        self.matcher = cv2.BFMatcher(cv2.NORM_L2)
        self.references = {}
        self.card_scores = OrderedDict()
        self.cache_dir = cache_dir / "sprites" if cache_dir is not None else None

    def features(self, gray, mask=None):
        points, desc = self.sift.detectAndCompute(gray, mask)
        return np.float32([point.pt for point in points]), desc

    def query_key(self, sprites):
        # Extra forms and rival families can both change an ambiguous match.
        return frozenset((sprite, family, self.references.get(sprite, (None, None))[1] is not None)
                         for sprite, family in sprites.items())

    def load(self, sprites, *, cached_only=False):
        missing = sorted(set(sprites) - self.references.keys())
        if not missing:
            return
        with ThreadPoolExecutor(max_workers=10) as pool:
            images = pool.map(lambda sprite: self.load_image(sprite, cached_only), missing)
            for sprite, image in zip(missing, images, strict=True):
                if image is None:
                    if not cached_only:
                        self.references[sprite] = (None, None)
                    continue
                gray = cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
                self.references[sprite] = self.features(gray, cv2.inRange(image[:, :, 3], 180, 255))

    @staticmethod
    def decode(content):
        if content:
            image = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_UNCHANGED)
            if image is not None and image.ndim == 3 and image.shape[2] == 4:
                return image
        return None

    def load_image(self, sprite, cached_only):
        path = self.cache_dir / f"{sprite}.png" if self.cache_dir is not None else None
        if path is not None:
            try:
                image = self.decode(path.read_bytes())
            except (OSError, cv2.error):
                image = None
            if image is not None:
                return image
        return None

    def matches(self, image, sprites):
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        key = gray.shape, sha256(gray).digest()
        scores = self.card_scores.setdefault(key, {})
        self.card_scores.move_to_end(key)
        if len(self.card_scores) > PORTRAIT_CACHE_SIZE:
            self.card_scores.popitem(last=False)

        # A different guide can request more sprites for the same portrait.
        missing = [sprite for sprite in sprites if sprite not in scores
                   and self.references.get(sprite, (None, None))[1] is not None]
        if missing:
            scores.update(self.score_sprites(gray, missing))
        return sorted(((scores[sprite], sprite) for sprite in sprites if scores.get(sprite)), reverse=True)

    def score_sprites(self, gray, sprites):
        scores = dict.fromkeys(sprites, 0)
        if gray.shape[0] < 110:
            scale = 110 / gray.shape[0]
            gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        points, desc = self.features(gray)
        if desc is None or len(desc) < 9:
            return scores
        for sprite in sprites:
            source, reference = self.references[sprite]
            pairs = self.matcher.knnMatch(reference, desc, k=2)
            matches = [first for pair in pairs if len(pair) == 2 for first, second in [pair]
                       if first.distance < .75 * second.distance]
            if len(matches) < 9:
                continue
            original = source[[match.queryIdx for match in matches]]
            target = points[[match.trainIdx for match in matches]]
            matrix, inliers = cv2.estimateAffinePartial2D(original, target, ransacReprojThreshold=4.)
            if matrix is None:
                continue
            good = inliers.ravel().astype(bool)
            count = len(set(map(tuple, target[good])))
            if count >= 9 and min(np.ptp(target[good], axis=0)) >= 17 and count >= len(matches) * .35:
                scores[sprite] = count
        return scores

    def identify(self, crop, sprites):
        family_scores = {}
        for score, sprite in self.matches(crop, sprites):
            family_scores.setdefault(sprites[sprite], score)
        scores = iter(family_scores.items())
        best = next(scores, None)
        _, rival = next(scores, (None, 0))
        if best is not None and best[1] >= rival + 4:
            return best
        return None

def card_selected(frame, point):
    x, y = point
    hsv = cv2.cvtColor(frame[y - 14:y + 18, x - 22:x + 22], cv2.COLOR_BGR2HSV)
    mark = cv2.inRange(hsv, (40, 125, 105), (76, 255, 255))
    # Deployed cards are dimmed except for the bright green check over the centre.
    return np.count_nonzero(mark) >= 55 and np.count_nonzero(hsv[:, :, 2] < 160) > hsv.size / 3 * .65


