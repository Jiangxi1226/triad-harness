"""仓库根目录的视觉校验入口：实际实现随技能注入到工作区。

  python tools/media.py validate deck.pptx

技能脚本在 skills/visual-check/media.py；运行时会复制到 .agent/skills/visual-check/media.py。
"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path


def main() -> int:
    script = Path(__file__).resolve().parents[1] / "skills" / "visual-check" / "media.py"
    sys.argv[0] = str(script)
    runpy.run_path(str(script), run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main())
