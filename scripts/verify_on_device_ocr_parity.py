"""Compare frozen Paddle and publisher ONNX inference on a generated receipt."""

import argparse
import json
import os
from pathlib import Path

from scripts.prepare_on_device_ocr import DEFAULT_OUTPUT, ROOT, file_matches, MANIFEST_PATH


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--paddle-model-root", type=Path, default=Path.home() / ".paddlex/official_models")
    parser.add_argument("--font", default="arial.ttf", help="TrueType font for the generated receipt")
    args = parser.parse_args()

    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    import cv2
    import numpy as np
    import onnxruntime as ort
    from paddle import inference
    from PIL import Image, ImageDraw, ImageFont
    from paddlex.inference.models.text_detection.processors import DBPostProcess
    from paddlex.inference.pipelines.components.common.crop_image_regions import CropByPolys

    accepted = json.loads((ROOT / "config/application_development_v1.json").read_text(encoding="utf-8"))
    mobile = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if ort.__version__ != mobile["onnx_runtime"]:
        raise RuntimeError(f"Parity probe requires ONNX Runtime {mobile['onnx_runtime']}")
    for name, pin in mobile["assets"].items():
        if not file_matches(args.assets / name, pin["bytes"], pin["sha256"]):
            raise RuntimeError(f"Android OCR asset does not match its pin: {name}")
    predictors = {}
    sessions = {}
    for role in ("detector", "recognizer"):
        files = {}
        for pin in accepted["profile"][role]:
            source = args.paddle_model_root / pin["path"]
            if not file_matches(source, pin["length"], pin["sha256"]):
                raise RuntimeError(f"Paddle model artifact does not match its pin: {pin['path']}")
            files[source.name] = str(source)
        config = inference.Config(files["inference.json"], files["inference.pdiparams"])
        config.disable_gpu()
        config.disable_mkldnn()
        config.disable_glog_info()
        config.set_cpu_math_library_num_threads(2)
        predictors[role] = inference.create_predictor(config)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        sessions[role] = ort.InferenceSession(str(args.assets / f"{role}.onnx"), options,
                                              providers=["CPUExecutionProvider"])

    def infer(role, data):
        predictor = predictors[role]
        predictor.get_input_handle(predictor.get_input_names()[0]).copy_from_cpu(data)
        predictor.run()
        paddle_result = predictor.get_output_handle(predictor.get_output_names()[0]).copy_to_cpu()
        session = sessions[role]
        onnx_result = session.run(None, {session.get_inputs()[0].name: data})[0]
        if paddle_result.shape != onnx_result.shape:
            raise RuntimeError(f"Output shapes disagree for {role}")
        difference = np.abs(paddle_result - onnx_result)
        metrics = {"max_absolute": float(difference.max()), "mean_absolute": float(difference.mean())}
        return paddle_result, onnx_result, metrics

    lines = ("PANTRYPROOF TEST MART", "03/12/2026", "BREAD         1      3.20",
             "MILK          2      9.80", "TOTAL              13.00")
    width, height = 640, 384
    image = Image.new("RGB", (width, height), "white")
    font = ImageFont.truetype(args.font, 34)
    draw = ImageDraw.Draw(image)
    for index, text in enumerate(lines):
        draw.text((36, 27 + index * 62), text, font=font, fill="black")
    pixels = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
    detection = pixels.astype(np.float32)
    std = np.array([0.229, 0.224, 0.225])
    detection *= (1 / 255 / std).astype(np.float32)
    detection += (-np.array([0.485, 0.456, 0.406]) / std).astype(np.float32)
    paddle_map, onnx_map, detector_metrics = infer("detector", detection.transpose((2, 0, 1))[None].copy())
    postprocess = DBPostProcess(thresh=0.3, box_thresh=0.6, max_candidates=3000, unclip_ratio=1.5)
    paddle_boxes, _ = postprocess([paddle_map], [(height, width, 1, 1)])
    onnx_boxes, _ = postprocess([onnx_map], [(height, width, 1, 1)])
    if not paddle_boxes[0].size or not np.array_equal(paddle_boxes[0], onnx_boxes[0]):
        raise RuntimeError("Decoded detector polygons differ or are empty")

    dictionary = [""] + json.loads((args.assets / "characters.json").read_text(encoding="utf-8")) + [" "]

    def ctc(result):
        best = result[0].argmax(axis=1).tolist()
        return "".join(dictionary[value] for pos, value in enumerate(best)
                       if value and (pos == 0 or best[pos - 1] != value))

    max_rec_difference = 0.0
    texts = []
    for crop in CropByPolys(det_box_type="quad")(pixels, paddle_boxes[0]):
        crop_width = int(np.ceil(48 * crop.shape[1] / crop.shape[0]))
        resized = cv2.resize(crop, (crop_width, 48))
        padded = np.zeros((1, 3, 48, max(320, crop_width)), np.float32)
        padded[..., :crop_width] = (resized.astype(np.float32).transpose((2, 0, 1)) / 255 - 0.5) / 0.5
        paddle_logits, onnx_logits, metrics = infer("recognizer", padded)
        text = ctc(paddle_logits)
        if text != ctc(onnx_logits):
            raise RuntimeError("Decoded recognizer text differs")
        texts.append(text)
        max_rec_difference = max(max_rec_difference, metrics["max_absolute"])
    if not any(texts):
        raise RuntimeError("Decoded recognizer text is empty")
    print(json.dumps({
        "generated_dimensions": [width, height],
        "detector_regions_with_identical_coordinates": len(paddle_boxes[0]),
        "detector_probability_errors": detector_metrics,
        "recognizer_max_absolute_probability_error": max_rec_difference,
        "identical_recognized_regions": texts,
    }, indent=2))


if __name__ == "__main__":
    main()
