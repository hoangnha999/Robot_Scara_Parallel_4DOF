"""Tai dataset tu file NDJSON (Ultralytics Platform) ve cau truc YOLO.

Chay:
  python training/download_dataset.py --ndjson "C:\\Users\\MSI\\Downloads\\cardboard-box-detectionv1iyolov11.ndjson"

Ket qua (mac dinh datasets/cardboard_box):
  images/{train,val,test}/*.jpg
  labels/{train,val,test}/*.txt   (dinh dang YOLO segment: class x1 y1 x2 y2 ...)
  data.yaml

Co the chay lai: anh da tai se duoc bo qua. Link anh het han 18/12/2026.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

DEFAULT_NDJSON = Path.home() / "Downloads" / "cardboard-box-detectionv1iyolov11.ndjson"
DEFAULT_OUT = Path(__file__).resolve().parents[1] / "datasets" / "cardboard_box"


def read_records(path: Path) -> tuple[dict, list[dict]]:
    header: dict = {}
    images: list[dict] = []
    with path.open(encoding="utf8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            if record.get("type") == "dataset":
                header = record
            elif record.get("type") == "image":
                images.append(record)
    return header, images


def label_text(record: dict) -> str:
    rows = []
    for seg in record.get("annotations", {}).get("segments", []):
        cls, coords = int(seg[0]), seg[1:]
        if len(coords) < 6 or len(coords) % 2:
            continue
        rows.append(f"{cls} " + " ".join(f"{v:.5f}" for v in coords))
    return "\n".join(rows)


def download(url: str, dest: Path, retries: int = 3) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                tmp.write_bytes(resp.read())
            tmp.replace(dest)
            return
        except Exception:
            if attempt == retries - 1:
                raise


def main() -> None:
    parser = argparse.ArgumentParser(description="Tai dataset NDJSON ve dang YOLO")
    parser.add_argument("--ndjson", type=Path, default=DEFAULT_NDJSON)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--workers", type=int, default=16)
    args = parser.parse_args()

    header, images = read_records(args.ndjson)
    names = header.get("class_names", {"0": "box"})
    print(f"{len(images)} anh, lop: {names}")

    jobs = []
    for rec in images:
        split = rec["split"]
        img_dir = args.out / "images" / split
        lbl_dir = args.out / "labels" / split
        img_dir.mkdir(parents=True, exist_ok=True)
        lbl_dir.mkdir(parents=True, exist_ok=True)
        dest = img_dir / rec["file"]
        # Anh khong co hop -> file .txt rong (anh nen)
        (lbl_dir / (dest.stem + ".txt")).write_text(label_text(rec), encoding="utf8")
        if not dest.exists():
            jobs.append((rec["url"], dest))

    print(f"Can tai {len(jobs)} anh ({len(images) - len(jobs)} da co)")
    failed = []
    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(download, url, dest): dest for url, dest in jobs}
        for fut in as_completed(futures):
            done += 1
            try:
                fut.result()
            except Exception as exc:
                failed.append((futures[fut], exc))
            if done % 200 == 0 or done == len(jobs):
                print(f"  {done}/{len(jobs)}", flush=True)

    yaml_lines = [
        f"path: {args.out.as_posix()}",
        "train: images/train",
        "val: images/val",
        "test: images/test",
        "names:",
    ]
    yaml_lines += [f"  {k}: {v}" for k, v in names.items()]
    (args.out / "data.yaml").write_text("\n".join(yaml_lines) + "\n", encoding="utf8")

    if failed:
        print(f"LOI: {len(failed)} anh khong tai duoc, vi du: {failed[0][0].name}: {failed[0][1]}")
        print("Chay lai lenh de tai tiep (link co the da het han).")
        sys.exit(1)
    print(f"Xong. data.yaml: {args.out / 'data.yaml'}")


if __name__ == "__main__":
    main()
