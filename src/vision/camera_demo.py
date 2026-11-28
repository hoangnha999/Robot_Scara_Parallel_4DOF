from .astra_camera import AstraCamera

import cv2


def main() -> None:
    camera = AstraCamera()
    try:
        backend = camera.open()
    except RuntimeError as exc:
        print(exc)
        return

    print(f"Da mo: {backend}. Nhấn q hoac Esc de thoat.")
    try:
        while True:
            frame, depth = camera.read()
            cv2.imshow("Vision - Astra/Camera", frame)
            if depth is not None:
                depth_view = cv2.convertScaleAbs(depth, alpha=0.05)
                cv2.imshow("Vision - Depth", depth_view)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q") or key == 27:
                break
    finally:
        camera.close()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()