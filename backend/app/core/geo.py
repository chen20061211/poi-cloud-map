"""坐标系转换工具（纯数学实现，零外部依赖）。

背景：OpenStreetMap 等开源地理数据源返回国际标准 **WGS-84** 坐标，
而高德地图前端底图采用中国测绘局 **GCJ-02**（火星坐标）。直接把 WGS-84
点位画在高德底图上会产生 300~500 米偏移，必须在入库前做纠偏转换。

境外坐标自动原样返回，不做偏移。
"""
from __future__ import annotations

import math

_PI = math.pi
_X_PI = math.pi * 3000.0 / 180.0
_A = 6378245.0              # Krasovsky 1940 长半轴
_EE = 0.00669342162296594323  # 偏心率平方


def out_of_china(lng: float, lat: float) -> bool:
    """判断坐标是否在中国大陆 GCJ-02 适用范围外（境外与港澳台均使用 WGS-84，不做偏移）。"""
    if not (72.004 <= lng <= 137.8347 and 0.8293 <= lat <= 55.8271):
        return True
    # 台湾本岛及周边：采用 WGS-84，不走大陆 GCJ-02 偏移
    if 119.3 <= lng <= 122.2 and 21.8 <= lat <= 25.4:
        return True
    # 香港（深圳河以南，避免误伤深圳福田/南山 22.50+ 区域）
    if 113.83 <= lng <= 114.44 and 22.15 <= lat <= 22.495:
        return True
    # 澳门
    if 113.52 <= lng <= 113.60 and 22.10 <= lat <= 22.215:
        return True
    return False


def _transform_lat(x: float, y: float) -> float:
    ret = (
        -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y
        + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    )
    ret += (20.0 * math.sin(6.0 * x * _PI) + 20.0 * math.sin(2.0 * x * _PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * _PI) + 40.0 * math.sin(y / 3.0 * _PI)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * _PI) + 320.0 * math.sin(y * _PI / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(x: float, y: float) -> float:
    ret = (
        300.0 + x + 2.0 * y + 0.1 * x * x
        + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    )
    ret += (20.0 * math.sin(6.0 * x * _PI) + 20.0 * math.sin(2.0 * x * _PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * _PI) + 40.0 * math.sin(x / 3.0 * _PI)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * _PI) + 300.0 * math.sin(x / 30.0 * _PI)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    """将 WGS-84 经纬度转换为高德底图使用的 GCJ-02 经纬度。"""
    if out_of_china(lng, lat):
        return round(lng, 6), round(lat, 6)
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * _PI
    magic = math.sin(radlat)
    magic = 1.0 - _EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1.0 - _EE)) / (magic * sqrtmagic) * _PI)
    dlng = (dlng * 180.0) / (_A / sqrtmagic * math.cos(radlat) * _PI)
    return round(lng + dlng, 6), round(lat + dlat, 6)


def bd09_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    """将百度地图 BD-09 经纬度转换为高德底图使用的 GCJ-02 经纬度。

    百度地图开放平台 Place API v2 默认返回 BD-09 坐标，入库前统一转为 GCJ-02，
    与高德 API 及经纠偏后的 OSM 坐标保持同一基准，避免多源点位叠加漂移。
    """
    if out_of_china(lng, lat):
        return round(lng, 6), round(lat, 6)
    x = lng - 0.0065
    y = lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * _X_PI)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * _X_PI)
    gcj_lng = z * math.cos(theta)
    gcj_lat = z * math.sin(theta)
    return round(gcj_lng, 6), round(gcj_lat, 6)
