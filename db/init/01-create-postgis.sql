-- 启用 PostGIS 空间扩展（幂等，仅首次初始化数据库时执行）
-- 用于「附近银行/小区」的空间索引查询（ST_DWithin + GiST）
CREATE EXTENSION IF NOT EXISTS postgis;
