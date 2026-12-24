"""Move runtime data from the previous project layout without overwriting it."""
from pathlib import Path


def migrate_runtime_data(project_root: Path) -> None:
    moves = (
        (project_root / "config" / "camera_robot_translation.json",
         project_root / "giaodien" / "config" / "camera_robot_translation.json"),
        (project_root / "Anh_chup", project_root / "giaodien" / "Anh_chup"),
        (project_root / "src" / "vision" / "OpenNI2", project_root / "vision" / "OpenNI2"),
    )
    pending = [(source, destination) for source, destination in moves if source.exists()]
    for source, destination in pending:
        if destination.exists():
            raise RuntimeError(
                f"Cả hai vị trí dữ liệu đều tồn tại: {source} và {destination}. "
                "Hãy kiểm tra và hợp nhất thủ công trước khi chạy."
            )
    for source, destination in pending:
        destination.parent.mkdir(parents=True, exist_ok=True)
        source.rename(destination)
