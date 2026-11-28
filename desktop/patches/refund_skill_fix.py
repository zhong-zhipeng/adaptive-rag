"""Fix the upstream refund skill mapping in the bundled RAG app.

Root cause: intent 'refund' mapped to 'return_handling', whose tool list only
had create_return_request. The model therefore never saw create_refund_request
and could not emit it in the plan. This patch restores a dedicated refund
skill and updates the intent mapping.
Idempotent: safe to run on every rebuild.
"""

import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
loader = root / "app/skills/loader.py"
s = loader.read_text(encoding="utf-8")

if "refund_handling" in s:
    print("refund skill patch already applied")
    raise SystemExit(0)

old_map = '    "refund": "return_handling",\n'
new_map = '    "refund": "refund_handling",\n'
if s.count(old_map) != 1:
    raise SystemExit(f"intent map: expected 1 anchor, got {s.count(old_map)}")
s = s.replace(old_map, new_map, 1)

loader.write_text(s, encoding="utf-8")

skill = {
    "name": "refund_handling",
    "description": "仅退款申请：核对订单、说明退款政策、生成待确认退款申请。",
    "triggers": ["申请退款", "帮我退款", "我要退款", "退钱", "退款"],
    "tools": [
        "get_order",
        "get_order_items",
        "get_refund_status",
        "search_knowledge",
        "create_refund_request",
    ],
    "steps": [
        "核对订单号与订单状态",
        "检索退款政策与到账时效",
        "如需提交申请则创建待确认退款操作",
        "收到确认后执行退款申请",
    ],
}
path = root / "app/skills/definitions/refund_handling.json"
path.write_text(json.dumps(skill, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

print("refund skill patch applied")
