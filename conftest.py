# 确保 pytest 从仓库根目录导入 app 包（无需安装）。
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
