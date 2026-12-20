import asyncio
import io
import math
import os
import sys
import threading
import types

import numpy as np
from PIL import Image, ImageOps

from modules.utils import http
from modules.utils.logger import get_logger

logger = get_logger('yolo')

_runtime_ready = False
_runtime_lock = threading.Lock()


def _ensure_yolo_modules(torch, nn):
    global _runtime_ready
    with _runtime_lock:
        if _runtime_ready:
            return

        def fuse_conv_and_bn(convolution, batch_norm):
            fused = nn.Conv2d(
                convolution.in_channels,
                convolution.out_channels,
                kernel_size=convolution.kernel_size,
                stride=convolution.stride,
                padding=convolution.padding,
                dilation=convolution.dilation,
                groups=convolution.groups,
                bias=True,
            ).requires_grad_(False)
            weight_conv = convolution.weight.clone().view(convolution.out_channels, -1)
            weight_bn = torch.diag(batch_norm.weight.div(torch.sqrt(batch_norm.eps + batch_norm.running_var)))
            fused.weight.copy_(torch.mm(weight_bn, weight_conv).view(fused.weight.shape))
            bias_conv = torch.zeros(convolution.weight.size(0), device=convolution.weight.device) if convolution.bias is None else convolution.bias
            bias_bn = batch_norm.bias - batch_norm.weight.mul(batch_norm.running_mean).div(torch.sqrt(batch_norm.running_var + batch_norm.eps))
            fused.bias.copy_(torch.mm(weight_bn, bias_conv.reshape(-1, 1)).reshape(-1) + bias_bn)
            return fused

        class Conv(nn.Module):
            def forward(self, tensor):
                return self.act(self.bn(self.conv(tensor)))

            def forward_fuse(self, tensor):
                return self.act(self.conv(tensor))

        class Bottleneck(nn.Module):
            def forward(self, tensor):
                residual = self.cv2(self.cv1(tensor))
                return tensor + residual if self.add else residual

        class C3(nn.Module):
            def forward(self, tensor):
                return self.cv3(torch.cat((self.m(self.cv1(tensor)), self.cv2(tensor)), 1))

        class SPPF(nn.Module):
            def forward(self, tensor):
                hidden = self.cv1(tensor)
                pool_one = self.m(hidden)
                pool_two = self.m(pool_one)
                return self.cv2(torch.cat((hidden, pool_one, pool_two, self.m(pool_two)), 1))

        class Concat(nn.Module):
            def forward(self, tensors):
                return torch.cat(tensors, self.d)

        class Detect(nn.Module):
            def forward(self, features):
                outputs = []
                for index in range(self.nl):
                    layer_out = self.m[index](features[index])
                    batch_size, _, height, width = layer_out.shape
                    layer_out = layer_out.view(batch_size, self.na, self.no, height, width).permute(0, 1, 3, 4, 2).contiguous()
                    stride = self.stride[index].to(device=layer_out.device, dtype=layer_out.dtype)
                    anchors = self.anchors[index].to(device=layer_out.device, dtype=layer_out.dtype)
                    grid_y, grid_x = torch.meshgrid(
                        torch.arange(height, device=layer_out.device),
                        torch.arange(width, device=layer_out.device),
                        indexing='ij',
                    )
                    grid = torch.stack((grid_x, grid_y), 2).expand((1, self.na, height, width, 2)).float()
                    anchor_grid = (anchors * stride).view((1, self.na, 1, 1, 2)).expand((1, self.na, height, width, 2)).float()
                    activated = layer_out.sigmoid()
                    centers = (activated[..., 0:2] * 2 - 0.5 + grid) * stride
                    sizes = (activated[..., 2:4] * 2) ** 2 * anchor_grid
                    outputs.append(torch.cat((centers, sizes, activated[..., 4:]), -1).view(batch_size, -1, self.no))
                return torch.cat(outputs, 1)

        class Model(nn.Module):
            def forward(self, tensor):
                saved = []
                for module in self.model:
                    if module.f != -1:
                        tensor = saved[module.f] if isinstance(module.f, int) else [tensor if source == -1 else saved[source] for source in module.f]
                    tensor = module(tensor)
                    saved.append(tensor if module.i in self.save else None)
                return tensor

            def fuse(self):
                for module in self.modules():
                    if isinstance(module, Conv) and hasattr(module, 'bn'):
                        module.conv = fuse_conv_and_bn(module.conv, module.bn)
                        delattr(module, 'bn')
                        module.forward = module.forward_fuse
                return self

        models_package = types.ModuleType('models')
        common_module = types.ModuleType('models.common')
        yolo_module = types.ModuleType('models.yolo')
        for item in (Conv, Bottleneck, C3, SPPF, Concat):
            setattr(common_module, item.__name__, item)
        for item in (Detect, Model):
            setattr(yolo_module, item.__name__, item)
        models_package.common = common_module
        models_package.yolo = yolo_module
        sys.modules['models'] = models_package
        sys.modules['models.common'] = common_module
        sys.modules['models.yolo'] = yolo_module
        _runtime_ready = True


class YoloSolver:
    def __init__(self, model_path, size=640, confidence=0.25, iou_threshold=0.45, model_url=None):
        self.model_path = model_path
        self.size = size
        self.confidence = confidence
        self.iou_threshold = iou_threshold
        self.model_url = model_url
        self.network = None
        self.names = None
        self.stride = 32
        self.device = None
        self.lock = threading.Lock()

    def _load(self):
        import torch
        import torch.nn as nn
        import torchvision.ops

        if not os.path.isfile(self.model_path):
            if not self.model_url:
                raise FileNotFoundError(self.model_path)
            logger.info(f'Downloading {self.model_path}')
            http.download_file(self.model_url, self.model_path)

        _ensure_yolo_modules(torch, nn)
        device = torch.device('cuda:0' if torch.cuda.is_available() else 'cpu')
        checkpoint = torch.load(self.model_path, map_location=device, weights_only=False)
        network = (checkpoint.get('ema') or checkpoint['model']).float().eval().fuse().to(device)
        self.names = network.names
        self.stride = int(network.stride.max()) if hasattr(network, 'stride') else 32
        self.device = device
        self.network = network
        logger.debug(f'Loaded {self.model_path} ({device.type.upper()})')

    def preload(self):
        with self.lock:
            if self.network is None:
                self._load()

    def predict(self, data, max_count=0):
        import torch
        import torchvision.ops

        with self.lock:
            if self.network is None:
                self._load()

            source = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert('RGB')
            width, height = source.size
            ratio = min(self.size / height, self.size / width)
            new_width, new_height = int(round(width * ratio)), int(round(height * ratio))
            target_height = math.ceil((height * ratio) / self.stride) * self.stride
            target_width = math.ceil((width * ratio) / self.stride) * self.stride
            pad_width = (target_width - new_width) / 2
            pad_height = (target_height - new_height) / 2

            if (width, height) != (new_width, new_height):
                source = source.resize((new_width, new_height), Image.BILINEAR)

            top, bottom = int(round(pad_height - 0.1)), int(round(pad_height + 0.1))
            left, right = int(round(pad_width - 0.1)), int(round(pad_width + 0.1))
            canvas = Image.new('RGB', (new_width + left + right, new_height + top + bottom), (114, 114, 114))
            canvas.paste(source, (left, top))
            padded = np.asarray(canvas)
            tensor = torch.from_numpy(np.ascontiguousarray(padded.transpose((2, 0, 1)))).to(self.device).float().div(255.0).unsqueeze(0)

            with torch.inference_mode():
                predictions = self.network(tensor)[0]

        predictions = predictions[predictions[:, 4] > self.confidence]
        if not predictions.shape[0]:
            return ''

        class_scores = predictions[:, 5:] * predictions[:, 4:5]
        scores, class_ids = class_scores.max(1)
        valid = scores > self.confidence
        predictions, scores, class_ids = predictions[valid], scores[valid], class_ids[valid]
        if not predictions.shape[0]:
            return ''

        center_x, center_y, box_width, box_height = predictions[:, 0], predictions[:, 1], predictions[:, 2], predictions[:, 3]
        boxes = torch.stack(
            (center_x - box_width / 2, center_y - box_height / 2, center_x + box_width / 2, center_y + box_height / 2),
            1,
        )
        keep = torchvision.ops.nms(boxes, scores, self.iou_threshold)
        if max_count:
            keep = keep[:max_count]
        boxes = boxes[keep]
        class_ids = class_ids[keep]
        order = torch.argsort(boxes[:, 0])
        return ''.join(str(self.names[int(class_ids[index])]) for index in order)

    async def solve(self, url, max_count=0):
        if self.network is None:
            await asyncio.to_thread(self.preload)
        data = await http.fetch_bytes(url, timeout=15, attempts=http.DEFAULT_ATTEMPTS)
        return await asyncio.to_thread(self.predict, data, max_count)
