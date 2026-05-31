"""
MapAPI  v2.0
=============
企业园区导航 + 真实高德地图 API

支持：
  - geocode()：地址 → 经纬度
  - route()：驾车/步行路线规划
  - transit_route()：公共交通路线
  - mock 降级：无 API Key 时返回合理的模拟数据

高德 API Key 配置方式（三选一）：
  1. config.json → tools.map_api.api_key
  2. 环境变量 AMAP_API_KEY
  3. 直接传参 MapAPI(api_key="xxx")

获取免费 Key：https://lbs.amap.com → 注册 → 创建应用 → Web服务
"""

import os
import json
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path
from typing import Optional, Dict


class MapAPI:

    def __init__(
            self,
            api_key: Optional[str] = None,
            config_path: str = "config.json",
    ):
        # 默认 API 端点
        self.geocode_url = "https://restapi.amap.com/v3/geocode/geo"
        self.driving_url = "https://restapi.amap.com/v3/direction/driving"
        self.walking_url = "https://restapi.amap.com/v3/direction/walking"
        self.transit_url = "https://restapi.amap.com/v3/direction/transit/integrated"

        # API Key 优先级：参数 > config.json > 环境变量
        self.api_key = api_key or "63645a8e087acb4da95ce513752e1d7f"
        self._load_config(config_path)
        if not self.api_key:
            self.api_key = os.environ.get("AMAP_API_KEY", "")

        self._geocode_cache: Dict[str, dict] = {}

        if self.api_key:
            print(f"  [map_api] 高德地图 API 已配置 ✓")
        else:
            print(f"  [map_api] 未配置 API Key，使用 Mock 模式")

    # ═══════════════════════════════════════════════════════════
    # 配置加载
    # ═══════════════════════════════════════════════════════════

    def _load_config(self, config_path: str):
        """从 config.json 读取地图配置"""
        # 兼容相对路径和绝对路径
        paths_to_try = [
            config_path,
            str(Path(__file__).resolve().parent.parent / "config.json"),
        ]
        for path in paths_to_try:
            if not os.path.exists(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    config = json.load(f)

                # 兼容两种配置结构
                map_cfg = (
                    config.get("tools", {}).get("map_api", {})
                    or config.get("map_api", {})
                )

                if map_cfg.get("api_key"):
                    self.api_key     = map_cfg["api_key"]
                self.geocode_url = map_cfg.get("geocode_url", self.geocode_url)
                self.driving_url = map_cfg.get("driving_url", self.driving_url)
                self.transit_url = map_cfg.get("transit_url", self.transit_url)
                return
            except Exception as e:
                print(f"  [map_api] Config load error: {e}")

    # ═══════════════════════════════════════════════════════════
    # 核心方法
    # ═══════════════════════════════════════════════════════════

    def geocode(self, address: str, city: str = "") -> dict:
        """
        地址转经纬度。
        返回：{"status": "ok", "location": {"lng": ..., "lat": ..., "address": ...}}
        """
        if address in self._geocode_cache:
            return self._geocode_cache[address]

        if not self.api_key:
            return self._mock_geocode(address)

        try:
            params = urllib.parse.urlencode({
                "key":     self.api_key,
                "address": address,
                "city":    city,
                "output":  "json",
            })
            url = f"{self.geocode_url}?{params}"

            with urllib.request.urlopen(url, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            if data.get("status") == "1" and data.get("geocodes"):
                gc  = data["geocodes"][0]
                lng, lat = gc["location"].split(",")
                result = {
                    "status": "ok",
                    "source": "amap",
                    "location": {
                        "address": gc.get("formatted_address", address),
                        "lng":     float(lng),
                        "lat":     float(lat),
                        "level":   gc.get("level", ""),
                    }
                }
                self._geocode_cache[address] = result
                return result
            else:
                return self._mock_geocode(address)

        except Exception as e:
            print(f"  [map_api] geocode error: {e}")
            return self._mock_geocode(address)

    def route(
            self,
            origin: str,
            destination: str,
            mode: str = "walking",
    ) -> dict:
        """
        路线规划。
        mode: walking（步行）| driving（驾车）| transit（公交）
        返回：{"status": "ok", "origin": ..., "destination": ..., "route": {...}}
        """
        if not self.api_key:
            return self._mock_route(origin, destination, mode)

        try:
            # 先将地名转为经纬度
            origin_geo = self.geocode(origin)
            dest_geo   = self.geocode(destination)

            if origin_geo["status"] != "ok" or dest_geo["status"] != "ok":
                return self._mock_route(origin, destination, mode)

            orig_loc = f"{origin_geo['location']['lng']},{origin_geo['location']['lat']}"
            dest_loc = f"{dest_geo['location']['lng']},{dest_geo['location']['lat']}"

            # 选择路线规划端点
            if mode == "driving":
                url_base = self.driving_url
            elif mode == "transit":
                return self._transit_route(origin, destination, orig_loc, dest_loc)
            else:
                url_base = self.walking_url

            params = urllib.parse.urlencode({
                "key":         self.api_key,
                "origin":      orig_loc,
                "destination": dest_loc,
                "output":      "json",
            })
            url = f"{url_base}?{params}"

            with urllib.request.urlopen(url, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            if data.get("status") == "1":
                route_data = data.get("route", {})
                paths      = route_data.get("paths", [{}])
                path       = paths[0] if paths else {}
                distance   = int(path.get("distance", 0))
                duration   = int(path.get("duration", 0))

                # 提取步骤
                steps = []
                for step in path.get("steps", [])[:6]:
                    instruction = step.get("instruction", "")
                    if instruction:
                        dist = int(step.get("distance", 0))
                        steps.append(f"{instruction}（{dist}米）")

                return {
                    "status":      "ok",
                    "source":      "amap",
                    "origin":      {"name": origin,      "address": origin_geo["location"]["address"]},
                    "destination": {"name": destination, "address": dest_geo["location"]["address"]},
                    "route": {
                        "distance_m":   distance,
                        "distance_km":  round(distance / 1000, 1),
                        "duration_min": round(duration / 60, 1),
                        "mode":         mode,
                        "steps":        steps,
                        "summary":      f"从{origin}步行{round(distance/1000,1)}公里到{destination}，约{round(duration/60,1)}分钟",
                    }
                }
            else:
                print(f"  [map_api] route API error: {data.get('info')}")
                return self._mock_route(origin, destination, mode)

        except Exception as e:
            print(f"  [map_api] route error: {e}")
            return self._mock_route(origin, destination, mode)

    def _transit_route(
            self,
            origin: str,
            destination: str,
            orig_loc: str,
            dest_loc: str,
    ) -> dict:
        """公共交通路线"""
        try:
            params = urllib.parse.urlencode({
                "key":         self.api_key,
                "origin":      orig_loc,
                "destination": dest_loc,
                "city":        "全国",
                "output":      "json",
            })
            url = f"{self.transit_url}?{params}"

            with urllib.request.urlopen(url, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            if data.get("status") == "1":
                route_data = data.get("route", {})
                distance   = int(route_data.get("distance", 0))
                transits   = route_data.get("transits", [{}])
                transit    = transits[0] if transits else {}
                duration   = int(transit.get("duration", 0))
                cost       = transit.get("cost", "0")

                # 提取换乘步骤
                steps = []
                for seg in transit.get("segments", []):
                    bus = seg.get("bus", {})
                    for line in bus.get("buslines", []):
                        steps.append(
                            f"乘坐 {line.get('name','公交')} "
                            f"({line.get('departure_stop',{}).get('name','')} → "
                            f"{line.get('arrival_stop',{}).get('name','')})"
                        )

                return {
                    "status":      "ok",
                    "source":      "amap",
                    "origin":      {"name": origin},
                    "destination": {"name": destination},
                    "route": {
                        "distance_km":  round(distance / 1000, 1),
                        "duration_min": round(duration / 60, 1),
                        "mode":         "transit",
                        "cost":         f"¥{cost}",
                        "steps":        steps,
                        "summary":      f"公交路线约{round(distance/1000,1)}公里，{round(duration/60,1)}分钟，票价{cost}元",
                    }
                }
        except Exception as e:
            print(f"  [map_api] transit error: {e}")

        return self._mock_route(origin, destination, "transit")

    # ═══════════════════════════════════════════════════════════
    # Mock 降级（无 API Key 时）
    # ═══════════════════════════════════════════════════════════

    def _mock_geocode(self, address: str) -> dict:
        """无 API Key 时的 Mock 地理编码"""
        mock_locations = {
            "hq":        {"lng": 121.4, "lat": 31.2,  "address": "总部大楼"},
            "airport":   {"lng": 121.8, "lat": 31.15, "address": "上海浦东国际机场"},
            "branch_sh": {"lng": 121.5, "lat": 31.23, "address": "上海市黄浦区南京东路200号"},
        }
        key = address.lower().replace(" ", "")
        for k, v in mock_locations.items():
            if k in key:
                return {"status": "ok", "source": "mock", "location": {**v, "address": v["address"]}}

        return {
            "status": "ok",
            "source": "mock",
            "location": {
                "address": address,
                "lng":     116.4,
                "lat":     39.9,
            }
        }

    def _mock_route(self, origin: str, destination: str, mode: str = "walking") -> dict:
        """
        无 API Key 时的 Mock 路线（返回合理格式，供 LLM 参考生成回答）。
        不再返回 'Fallback estimate' 这种对用户无意义的英文。
        """
        # 估算距离（简单 Mock）
        distance_km  = 0.5
        duration_min = 8
        if mode == "driving":
            distance_km  = 15.0
            duration_min = 30
        elif mode == "transit":
            distance_km  = 10.0
            duration_min = 45

        return {
            "status":      "mock",
            "source":      "mock",
            "origin":      {"name": origin,      "address": origin},
            "destination": {"name": destination, "address": destination},
            "route": {
                "distance_km":  distance_km,
                "duration_min": duration_min,
                "mode":         mode,
                "steps": [
                    f"从{origin}出发",
                    f"沿主路前行约{distance_km}公里",
                    f"到达{destination}",
                ],
                "summary": f"从{origin}前往{destination}，预计步行约{duration_min}分钟",
                "note":    "未配置高德 API Key，以上为估算数据。"
                           "在 config.json 的 tools.map_api.api_key 中填入高德 Key 可获得真实路线。",
            }
        }

    # ═══════════════════════════════════════════════════════════
    # 工具方法
    # ═══════════════════════════════════════════════════════════

    def list_topics(self):
        return ["route", "geocode", "transit"]

    def get_status(self) -> dict:
        return {
            "api_key_set": bool(self.api_key),
            "mode":        "amap" if self.api_key else "mock",
        }