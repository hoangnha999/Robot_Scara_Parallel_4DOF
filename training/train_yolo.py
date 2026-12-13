"""Huan luyen YOLO11 segment cho hop giay (1 lop: box).

Chay:
  python training/train_yolo.py                      # train 50 epoch, yolo11n-seg
  python training/train_yolo.py --epochs 100 --model yolo11s-seg.pt --batch 8
  python training/train_yolo.py --test               # chi danh gia best.pt tren tap test

Ket qua: runs/segment/<name>/weights/best.pt
RTX 3050 4GB: giu --batch 8 (giam xuong 4 neu het VRAM).
"""

from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / "datasets" / "cardboard_box" / "data.yaml"


def main() -> None:
    parser = argparse.ArgumentParser(description="Train YOLO11 segment")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--model", default="yolo11n-seg.pt")
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--imgsz", type=int, default=416)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--name", default="cardboard_box")
    parser.add_argument("--device", default="0", help="0 = GPU, cpu = CPU")
    parser.add_argument("--resume", action="store_true", help="tiep tuc lan train bi dung")
    parser.add_argument("--test", action="store_true", help="danh gia tren tap test")
    args = parser.parse_args()

    from ultralytics import YOLO

    project = ROOT / "runs" / "segment"
    weights_dir = project / args.name / "weights"
    if args.test:
        metrics = YOLO(str(weights_dir / "best.pt")).val(
            data=str(args.data), split="test", imgsz=args.imgsz, device=args.device
        )
        print(f"Box mAP50: {metrics.box.map50:.3f}  Mask mAP50: {metrics.seg.map50:.3f}")
        return

    if args.resume:
        YOLO(str(weights_dir / "last.pt")).train(resume=True)
        return

    YOLO(args.model).train(
        data=str(args.data),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        project=str(project),
        name=args.name,
        exist_ok=True,
        workers=4,
        patience=20,
    )
    print(f"Xong. Model: {weights_dir / 'best.pt'}")


if __name__ == "__main__":
    main()
