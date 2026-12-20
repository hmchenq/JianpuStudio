# 第三方组件与内置识图模型许可说明

简谱工坊（JianpuStudio）自身源码与原创内容采用 **GNU General Public License v3.0（GPL-3.0）** 许可（见根目录 `LICENSE`）。

本文件汇总源码仓库与 Windows 便携版中内置的第三方识图模型、OCR 组件及其他主要运行库的来源、版权与许可，方便再分发时保留必要的署名和许可文本。本文件不改变各第三方组件原有许可条款。

## 1. 内置识图模型与本地 OCR 引擎（需要署名）

“简谱工坊”的本地图片识谱（菜单/工具栏“识别图片 → 本地模型（离线）”）使用 **RapidOCR** 对整图做文字检测、方向分类和文字识别；简谱数字连通域分析、八度点/附点/减时线/小节线等版面几何分析、系统字体模板匹配以及简谱文本 DSL 生成，均由简谱工坊自行实现。

| 组件 | 版本 / 内置文件 | 许可 | 版权与来源 |
| --- | --- | --- | --- |
| RapidOCR（`rapidocr-onnxruntime`） | 1.2.3 | **Apache-2.0** | Copyright (c) 2021 RapidOCR Authors / RapidAI；<https://github.com/RapidAI/RapidOCR>；许可全文见 `licenses/RapidOCR-LICENSE.txt` |
| PP-OCRv3 文本检测模型 | `ch_PP-OCRv3_det_infer.onnx`（2,432,880 字节）<br>SHA-256：`3439588c030faea393a54515f51e983d8e155b19a2e8aba7891934c1cf0de526` | **Apache-2.0** | 模型权重版权归百度及/或对应的 PaddleOCR 权利方所有（Copyright (c) 2016 PaddlePaddle Authors）；来自 PaddleOCR（<https://github.com/PaddlePaddle/PaddleOCR>）PP-OCRv3 系列，由 RapidOCR 转换为 ONNX 并随包分发；许可全文见 `licenses/PaddleOCR-LICENSE.txt` |
| PP-OCRv3 文本识别模型 | `ch_PP-OCRv3_rec_infer.onnx`（10,690,752 字节）<br>SHA-256：`897a3ededb38fee0dae2c1ccee38241f37df202c9509e3abca02e9217c5ee615` | **Apache-2.0** | 同上 |
| PP-OCRv2 方向分类模型 | `ch_ppocr_mobile_v2.0_cls_infer.onnx`（585,532 字节）<br>SHA-256：`e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c` | **Apache-2.0** | 同上（PaddleOCR 的 `ch_ppocr_mobile_v2.0_cls` 文本方向分类模型） |

说明：

- 上述三个 ONNX 模型文件与 `rapidocr-onnxruntime` 均按 **Apache License 2.0** 分发。简谱工坊**未修改**模型权重与 RapidOCR 源码，仅将其作为整体随便携版一起分发并在运行时调用。
- 依据 Apache License 2.0 第 4 条，再分发时随附许可全文、保留原有版权与归属声明，并在 `README.md`、软件“关于”对话框和帮助“图片识谱提示”中注明 **RapidOCR / PaddleOCR · Apache-2.0** 及模型权重版权归属。
- 本仓库/便携包随附的许可原文：
  - `licenses/Apache-2.0.txt`：Apache License 2.0 标准全文；
  - `licenses/RapidOCR-LICENSE.txt`：RapidOCR 上游 `LICENSE`（Copyright (c) 2021 RapidOCR Authors / RapidAI）；
  - `licenses/PaddleOCR-LICENSE.txt`：PaddleOCR 上游 `LICENSE`（Copyright (c) 2016 PaddlePaddle Authors）。
- 模型来源与 RapidOCR 模型许可登记可参考 RapidOCR 官方文档：<https://rapidai.github.io/RapidOCRDocs/main/en/model_licenses/>。
- “外接视觉模型（OpenAI 兼容 API）”调用的是用户自行选择并配置的第三方服务，模型与接口使用条款由相应服务商/模型方规定，不包含在本软件内置模型中。

## 2. 其他主要第三方运行库（便携版附带）

| 组件 | 版本 | 许可 | 项目地址 |
| --- | --- | --- | --- |
| Python | 3.13 | PSF License | <https://www.python.org/psf/license/> |
| PySide6（Qt for Python） | 6.12.1 | LGPL-3.0（或 Qt 商业许可） | <https://pyside.org> |
| onnxruntime | 1.32.0 | MIT | <https://github.com/microsoft/onnxruntime> |
| OpenCV（opencv-python） | 5.1.0.95 | Apache-2.0 | <https://github.com/opencv/opencv-python> |
| NumPy | 2.5.5 | BSD-3-Clause | <https://numpy.org> |
| Pillow | 13.0.0 | MIT-CMU（HPND） | <https://python-pillow.org> |
| mido | 1.3.3 | MIT | <https://github.com/mido/mido> |
| pyclipper | 1.4.0 | MIT | <https://github.com/fonttools/pyclipper> |
| Shapely | 2.2.0 | BSD-3-Clause | <https://github.com/shapely/shapely> |
| PyYAML | 6.0.5 | MIT | <https://github.com/yaml/pyyaml> |
| six | 1.17.0 | MIT | <https://github.com/benjaminp/six> |
| PyInstaller（仅作为打包工具） | 6.22.3 | GPL-2.0-or-later（含 bootloader 例外） | <https://pyinstaller.org> |

各运行库的具体许可文本以对应项目官方仓库和发行包为准；Python 包自带的许可与元数据随 `_internal` 中对应 `*.dist-info` 一并分发。