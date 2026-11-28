"""补齐小区房产字段（均价/建成年代/物业费）——薄封装入口。

核心逻辑已收编进 app/services/estate_service.py，本脚本与
`POST /api/poi/estate/estimate` 走同一份代码，保证可复现、可留痕。

背景：高德 place/text 不返回房产字段，贝壳/链家等商业平台无免费额度，
且赛题红线禁止爬取房产网站。方案为「政府公开统计数据 + 小区特征加权」
的合规预估（详见 estate_service.py 模块注释），生成值标注
price_origin="estimated"（source 保留 amap / osm 等原始数据行来源），
用户纠错审核通过后可替换为真实值；每次执行写 data_versions 留痕。

用法（两者等价，二选一）：
  # 方式一：接口触发（推荐，Swagger /api/docs 可点，或 curl）
  curl -X POST "$BASE/api/poi/estate/estimate"

  # 方式二：服务器容器内直接跑本脚本
  docker compose exec backend python scripts/fill_community_fields.py
"""
import os
import sys

# 确保能 import app.* 包
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dotenv import load_dotenv

# 本地直跑时读 backend/.env；容器内走 docker-compose 注入
load_dotenv()

from app.core.database import SessionLocal  # noqa: E402
from app.services import estate_service  # noqa: E402


def main():
    db = SessionLocal()
    try:
        result = estate_service.run_estimation(db)

        filled, total = result["filled"], result["total"]
        print(f"\n完成：{filled}/{total} 个小区已补齐房产字段（price_origin=estimated，source 不变）\n")
        print(f"{'区县':<12} {'数量':>5} {'均价区间(元/㎡)':<22} {'均值':>10}")
        print("-" * 55)
        for row in result["by_district"]:
            print(
                f"{row['district']:<12} {row['count']:>5} "
                f"{row['min']:>8.0f} – {row['max']:<10.0f} {row['avg']:>10.0f}"
            )

        print("\n物业费分布：高端 3.5 / 普通 2.0 / 老旧 1.2 元/㎡/月（由小区名特征推断）")
        print("建成年代：各区县合理年份段内随机（参考深圳市住建局 2024 年房产报告）")
        print(f"版本记录已写入 data_versions.id={result['version_id']}\n")

    finally:
        db.close()


if __name__ == "__main__":
    main()