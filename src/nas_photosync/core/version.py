"""
包版本号

这里保存唯一的静态版本号，``nas_photosync.__version__`` 与 CLI ``--version``
都从这里读取，``devtools/checks/check-version.py`` 负责与 ``pyproject.toml`` 校验。
"""

__version__ = "0.10.0"
