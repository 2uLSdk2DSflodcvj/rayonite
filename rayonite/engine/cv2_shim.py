"""A tiny stand-in for the few OpenCV calls pdf2docx makes.

OpenCV adds ~150 MB to the packaged app while pdf2docx only uses it to decode
and rotate images and to look for vector-graphic regions. Packaged builds leave
OpenCV out and register this module as `cv2`; contour detection then simply
finds nothing, so vector drawings are kept as regular shapes.
"""

from __future__ import annotations

import io
import math

import numpy as np

RAYONITE_SHIM = True

IMREAD_COLOR = 1
COLOR_BGR2GRAY = 6
THRESH_BINARY_INV = 1
RETR_TREE = 3
CHAIN_APPROX_SIMPLE = 2


def imdecode(buf, flags=IMREAD_COLOR):
    from PIL import Image

    with Image.open(io.BytesIO(np.asarray(buf, dtype=np.uint8).tobytes())) as im:
        rgb = np.asarray(im.convert("RGB"))
    return rgb[:, :, ::-1].copy()


def imencode(ext: str, img):
    from PIL import Image

    arr = np.asarray(img)
    if arr.ndim == 3 and arr.shape[2] >= 3:
        arr = arr[:, :, 2::-1] if arr.shape[2] == 3 else arr[:, :, [2, 1, 0, 3]]
    buf = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(arr)).save(buf, "PNG" if ext.lower().endswith("png") else "JPEG")
    return True, np.frombuffer(buf.getvalue(), dtype=np.uint8)


def cvtColor(img, code):
    arr = np.asarray(img, dtype=np.float32)
    if code == COLOR_BGR2GRAY and arr.ndim == 3:
        gray = arr[:, :, 0] * 0.114 + arr[:, :, 1] * 0.587 + arr[:, :, 2] * 0.299
        return np.clip(gray + 0.5, 0, 255).astype(np.uint8)
    return np.asarray(img)


def threshold(src, thresh, maxval, kind):
    arr = np.asarray(src)
    if kind == THRESH_BINARY_INV:
        out = np.where(arr > thresh, 0, maxval)
    else:
        out = np.where(arr > thresh, maxval, 0)
    return thresh, out.astype(np.uint8)


def findContours(image, mode, method):
    return (), np.zeros((1, 0, 4), dtype=np.int32)


def boundingRect(points):
    pts = np.asarray(points).reshape(-1, 2)
    if pts.size == 0:
        return 0, 0, 0, 0
    x0, y0 = pts.min(axis=0)
    x1, y1 = pts.max(axis=0)
    return int(x0), int(y0), int(x1 - x0 + 1), int(y1 - y0 + 1)


def getRotationMatrix2D(center, angle, scale):
    a = math.radians(angle)
    alpha, beta = scale * math.cos(a), scale * math.sin(a)
    cx, cy = center
    return np.array([[alpha, beta, (1 - alpha) * cx - beta * cy],
                     [-beta, alpha, beta * cx + (1 - alpha) * cy]], dtype=np.float64)


def warpAffine(img, matrix, dsize):
    from PIL import Image

    m = np.vstack([np.asarray(matrix, dtype=np.float64), [0.0, 0.0, 1.0]])
    inv = np.linalg.inv(m)
    arr = np.asarray(img)
    im = Image.fromarray(np.ascontiguousarray(arr))
    out = im.transform((int(dsize[0]), int(dsize[1])), Image.Transform.AFFINE,
                       tuple(inv[:2].reshape(-1)), resample=Image.Resampling.BILINEAR)
    return np.asarray(out)


def rectangle(img, *args, **kwargs):
    return img


def imshow(*args, **kwargs) -> None:
    return None


def waitKey(*args, **kwargs) -> int:
    return -1


def install() -> None:
    """Register the shim as `cv2` when the real OpenCV is not installed."""
    import importlib.util
    import sys

    if "cv2" not in sys.modules and importlib.util.find_spec("cv2") is None:
        sys.modules["cv2"] = sys.modules[__name__]
