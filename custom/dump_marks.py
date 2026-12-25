"""把当前画面所有未识别背包物品的 48x48 图标落盘，供做星徽模板。只读。"""
import sys
from pathlib import Path

# §521 相对路径：custom/ 的上一级即 March7thAssistant 根
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2

from tasks.weekly.currency_wars import CurrencyWars
from tasks.weekly.currency_wars_ui import equipment_name
from custom.core import perception
from custom.core.state import MatchState

frame = CurrencyWars._capture()
print("page:", frame.page, "stage:", frame.stage)
out = Path(__file__).resolve().parent / "data" / "marks"
out.mkdir(parents=True, exist_ok=True)
identified, unknown = perception.scan_emblems(frame, MatchState())
print("identified:", identified)
for x, y in unknown:
    mark = frame.crop((x - 24, y - 24, x + 24, y + 24))
    cv2.imwrite(str(out / f"{x}_{y}.png"), mark[:, :, ::-1])
    print("saved", x, y)
