"""Finding faces in the source and restoring them in the upscaled result."""

from __future__ import annotations

from importlib import resources

import cv2
import numpy as np
import torch
from spandrel import ModelLoader

from .errors import EngineError
from .models import ModelSpec

SIZE = 512
# Where GFPGAN expects the eyes, nose tip and mouth corners in its 512 px input.
TEMPLATE = np.array(
    [
        [192.98138, 239.94708],
        [318.90277, 240.1936],
        [256.63416, 314.01935],
        [201.26117, 371.41043],
        [313.08905, 371.15118],
    ],
    dtype=np.float32,
)
MAX_DETECT_SIDE = 1600


def detect_faces(rgb: np.ndarray, threshold: float = 0.75) -> np.ndarray:
    """Five landmarks per face, shape ``(n, 5, 2)``, in image pixels."""
    height, width = rgb.shape[:2]
    shrink = min(1.0, MAX_DETECT_SIDE / max(height, width))
    size = (max(1, round(width * shrink)), max(1, round(height * shrink)))
    small = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA) if shrink < 1 else rgb
    model = resources.files("sdx4") / "data" / "face_detection_yunet_2023mar.onnx"
    with resources.as_file(model) as path:
        detector = cv2.FaceDetectorYN.create(str(path), "", size, threshold)
    _, found = detector.detect(cv2.cvtColor(small, cv2.COLOR_RGB2BGR))
    if found is None:
        return np.empty((0, 5, 2), dtype=np.float32)
    points = found[:, 4:14].reshape(-1, 5, 2)
    # YuNet lists the person's right eye first, which is the left one in the image.
    return points * [width / size[0], height / size[1]]


def _soft_mask() -> np.ndarray:
    mask = np.zeros((SIZE, SIZE), dtype=np.float32)
    edge = 48
    mask[edge:-edge, edge:-edge] = 1
    return cv2.GaussianBlur(mask, (0, 0), edge / 3)


class FaceRestorer:
    def __init__(self, spec: ModelSpec, device: torch.device):
        if not spec.installed:
            raise EngineError(f"{spec.name} hasn't been downloaded yet.")
        self.device = device
        self.model = ModelLoader(device="cpu").load_from_file(spec.path).model.to(device).eval()
        self.mask = _soft_mask()

    @torch.inference_mode()
    def _restore(self, face: np.ndarray) -> np.ndarray:
        x = torch.from_numpy(face.astype(np.float32) / 127.5 - 1).permute(2, 0, 1)[None]
        y = self.model(x.to(self.device), return_rgb=False, randomize_noise=False)[0]
        return ((y[0].permute(1, 2, 0).float().cpu().numpy() + 1) * 127.5).clip(0, 255)

    def apply(self, image: np.ndarray, landmarks: np.ndarray, strength: float) -> None:
        """Restore one face of ``image`` in place."""
        matrix, _ = cv2.estimateAffinePartial2D(
            landmarks.astype(np.float32), TEMPLATE, method=cv2.LMEDS
        )
        if matrix is None:
            return
        inverse = cv2.invertAffineTransform(matrix)
        corners = np.array([[0, 0], [SIZE, 0], [SIZE, SIZE], [0, SIZE]], dtype=np.float64)
        box = corners @ inverse[:, :2].T + inverse[:, 2]
        height, width = image.shape[:2]
        x0, y0 = np.clip(np.floor(box.min(0)).astype(int), 0, [width, height])
        x1, y1 = np.clip(np.ceil(box.max(0)).astype(int) + 1, 0, [width, height])
        if x1 <= x0 or y1 <= y0:
            return
        region = image[y0:y1, x0:x1]
        # Work only on the region around the face, in its own coordinates.
        to_face = matrix.copy()
        to_face[:, 2] += matrix[:, :2] @ [x0, y0]
        factor = np.hypot(*matrix[:, 0])
        source = region
        if factor < 0.5:  # avoid aliasing when a big face is shrunk to 512 px
            source = cv2.GaussianBlur(region, (0, 0), 0.5 / factor)
        face = cv2.warpAffine(
            source, to_face, (SIZE, SIZE), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101
        )
        restored = self._restore(face)
        size = (x1 - x0, y1 - y0)
        back = {"flags": cv2.WARP_INVERSE_MAP | cv2.INTER_CUBIC}
        pasted = cv2.warpAffine(restored, to_face, size, **back)
        mask = cv2.warpAffine(
            self.mask, to_face, size, flags=cv2.WARP_INVERSE_MAP | cv2.INTER_LINEAR
        )[:, :, None]
        mask = mask * strength
        region[:] = (region * (1 - mask) + pasted * mask).clip(0, 255).round().astype(np.uint8)
