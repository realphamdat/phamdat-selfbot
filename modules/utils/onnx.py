import asyncio
import io
import os
import threading

import numpy as np
from PIL import Image

from modules.utils import http
from modules.utils.logger import get_logger

logger = get_logger('onnx')


class OnnxSolver:
    def __init__(self, model_path, classes, size, confidence, model_url=None):
        self.model_path = model_path
        self.classes = classes
        self.size = size
        self.confidence = confidence
        self.model_url = model_url
        self.session = None
        self.lock = threading.Lock()

    def _load(self):
        import onnxruntime

        if not os.path.isfile(self.model_path):
            if not self.model_url:
                raise FileNotFoundError(self.model_path)
            logger.info(f'Downloading {self.model_path}')
            http.download_file(self.model_url, self.model_path)

        onnxruntime.set_default_logger_severity(3)
        available = onnxruntime.get_available_providers()
        providers = ['CUDAExecutionProvider', 'CPUExecutionProvider'] if 'CUDAExecutionProvider' in available else ['CPUExecutionProvider']
        self.session = onnxruntime.InferenceSession(self.model_path, providers=providers)
        active_provider = self.session.get_providers()[0] if self.session.get_providers() else 'CPUExecutionProvider'
        logger.debug(f'Loaded {self.model_path} ({active_provider})')

    def preload(self):
        with self.lock:
            if self.session is None:
                self._load()

    def predict(self, data, max_count=0):
        with self.lock:
            if self.session is None:
                self._load()
            image = Image.open(io.BytesIO(data)).convert('RGB')
            scale = min(self.size / image.width, self.size / image.height)
            resized = image.resize((int(image.width * scale), int(image.height * scale)), Image.BILINEAR)
            canvas = Image.new('RGB', (self.size, self.size), (114, 114, 114))
            canvas.paste(resized, ((self.size - resized.width) // 2, (self.size - resized.height) // 2))
            tensor = np.expand_dims(np.transpose(np.asarray(canvas, dtype=np.float32) / 255.0, (2, 0, 1)), 0)
            rows = self.session.run(None, {self.session.get_inputs()[0].name: tensor})[0][0]

        detections = [(float(confidence), float(left_x + right_x) / 2, self.classes[int(class_index)]) for left_x, _, right_x, _, confidence, class_index in rows if confidence >= self.confidence]
        if max_count:
            detections = sorted(detections, reverse=True)[:max_count]
        return ''.join(character for _, _, character in sorted(detections, key=lambda item: item[1]))

    async def solve(self, url, max_count=0):
        if self.session is None:
            await asyncio.to_thread(self.preload)
        data = await http.fetch_bytes(url, timeout=15, attempts=http.DEFAULT_ATTEMPTS)
        return await asyncio.to_thread(self.predict, data, max_count)
