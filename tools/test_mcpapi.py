# test_amap_api.py
import os
import unittest
from .map_api import MapAPI  # 确保 map_api.py 在同一目录或已加入 PYTHONPATH


class TestMapAPI(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.api_key = os.environ.get("AMAP_API_KEY")
        if not cls.api_key:
            print("⚠️ AMAP_API_KEY 未配置！请先设置环境变量。")
        cls.map_api = MapAPI(api_key=cls.api_key)

    def test_geocode_alias(self):
        """测试 alias 名称是否能正确解析和获取经纬度"""
        location_name = "hq"  # alias
        result = self.map_api.geocode(location_name)
        print(f"\n🔹 测试 geocode('{location_name}')")
        print(f"返回结果: {result}")

        if self.api_key:
            # 如果有 API Key，检查是否获取到 lat/lon
            self.assertEqual(result["status"], "ok", "API key 已设置，但 geocode 返回失败")
            loc = result["location"]
            self.assertIn("lat", loc, "未获取到纬度")
            self.assertIn("lon", loc, "未获取到经度")
            print(f"✅ 实际经纬度: ({loc['lat']}, {loc['lon']})")
        else:
            # 没有 API Key，允许返回 local alias
            self.assertIn(result["status"], ["ok", "not_found"], "无 API Key 返回异常")
            if result["status"] == "ok":
                loc = result["location"]
                print(f"⚠️ 使用本地 alias 数据: {loc}")

    def test_route_between_aliases(self):
        """测试从一个 alias 到另一个 alias 的路线规划"""
        origin = "hq"
        destination = "branch_sh"
        result = self.map_api.route(origin, destination)
        print(f"\n🔹 测试 route('{origin}', '{destination}')")
        print(f"返回结果: {result}")

        if self.api_key and result["status"] == "ok":
            route = result["route"]
            self.assertIn("distance_km", route)
            self.assertIn("duration_min", route)
            print(f"✅ 距离: {route['distance_km']} km, 预计时间: {route['duration_min']} min")
        else:
            print(f"⚠️ 使用 fallback 路线或无 API Key: {result.get('route')}")

    def test_list_locations(self):
        """测试列出本地已知 alias"""
        locations = self.map_api.list_locations()
        print(f"\n🔹 测试 list_locations()")
        print(f"已知 alias 数量: {len(locations)}")
        self.assertGreater(len(locations), 0, "本地 alias 列表为空")
        for loc in locations:
            print(f" - {loc['name']} ({loc['address']})")


if __name__ == "__main__":
    unittest.main()