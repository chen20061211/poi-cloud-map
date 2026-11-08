# 前端多阶段构建：Node 构建 -> Nginx 托管
FROM node:20-alpine AS build
WORKDIR /app
# 同时复制 lock 文件，配合 npm ci 保证依赖版本可复现
COPY package.json package-lock.json ./
RUN npm ci --registry=https://registry.npmmirror.com
COPY . .
# 构建期自检：Vite 在 Key 为空时不会报错，只在运行时让地图加载失败。
# 这里把结果打印进构建日志，避免再出现「页面能开、地图全白」的静默故障。
RUN if grep -Eq '^VITE_AMAP_KEY=.+' .env 2>/dev/null; then \
        echo "✅ VITE_AMAP_KEY 已进入构建上下文"; \
    else \
        echo "⚠️  未检测到 VITE_AMAP_KEY，构建产物将无法加载高德地图"; \
    fi
RUN npm run build

FROM nginx:1.25-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
