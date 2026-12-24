from .astra_camera import AstraCamera, depth_at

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
            if depth is not None:
                h, w = depth.shape[:2]
                center_mm = depth_at(depth, w // 2, h // 2)
                text = f"Depth center: {center_mm:.0f} mm" if center_mm is not None else "Depth center: -"
                cv2.drawMarker(frame, (w // 2, h // 2), (0, 255, 255), cv2.MARKER_CROSS, 20, 2)
                cv2.putText(frame, text, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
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