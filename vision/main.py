import cv2


def main() -> None:
    camera = cv2.VideoCapture(0)

    if not camera.isOpened():
        print("Khong mo duoc camera. Kiem tra camera dang duoc bat va khong bi ung dung khac su dung.")
        return

    print("Camera da mo. Nhan 'q' hoac 'Esc' de thoat.")

    try:
        while True:
            opened, frame = camera.read()
            if not opened:
                print("Khong doc duoc khung hinh tu camera.")
                break

            cv2.imshow("Vision - Camera", frame)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q") or key == 27:
                break
    finally:
        camera.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()