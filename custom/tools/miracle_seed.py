"""§94 神迹模板种子入库：定性确认截图按栏位裁片入库。

用法（.98 venv python，cwd=March7thAssistant）：
  python custom/tools/miracle_seed.py <截图路径> <神迹名> <column>
裁片口径同 shop_card_image：x=367+269*column，(x+20,78,x+221,185)。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import cv2
import numpy as np

from custom.core import miracle_db


def main():
    shot, name, column = sys.argv[1], sys.argv[2], int(sys.argv[3])
    img = cv2.imdecode(np.fromfile(shot, dtype=np.uint8),
                       cv2.IMREAD_COLOR)
    if img is None:
        print("unreadable", shot)
        return 1
    img = img[:, :, ::-1]  # BGR→RGB，与 live crop 同口径
    x = 367 + 269 * column
    crop = img[78:185, x + 20:x + 221]
    before = miracle_db.score(crop, name)
    n = miracle_db.grow(name, crop, source="confirmed")
    print(name, "grow->", n, "score_before", before,
          "state", miracle_db.library_state())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
