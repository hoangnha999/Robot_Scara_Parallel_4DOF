"""Setup script for Robot SCARA Parallel 4DOF."""

from setuptools import setup, find_packages
from pathlib import Path

README = (Path(__file__).parent / "README.md").read_text(encoding="utf-8")

setup(
    name="robot-scara-4dof",
    version="1.0.0",
    description="Robot SCARA Parallel 4DOF control system with S7-1200 PLC and vision",
    long_description=README,
    long_description_content_type="text/markdown",
    author="Hoang Nha",
    author_email="hoangnha999@example.com",
    url="https://github.com/hoangnha999/Robot_Scara_Parallel_4DOF",
    license="Proprietary",
    packages=find_packages(where="src"),
    package_dir={"": "src"},
    python_requires=">=3.8",
    install_requires=[
        "python-snap7>=1.3",
        "opencv-python>=4.8",
        "numpy>=1.24",
        "Pillow>=10",
        "scikit-image>=0.21",
    ],
    extras_require={
        "dev": [
            "pytest>=7.0",
            "black>=23.0",
            "flake8>=6.0",
            "mypy>=1.0",
        ],
    },
    entry_points={
        "console_scripts": [
            "robot-scara=gui.main_window:main",
        ],
    },
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Intended Audience :: Manufacturing",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
    ],
)
