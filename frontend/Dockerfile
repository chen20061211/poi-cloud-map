# 前端多阶段构建：Node 构建 -> Nginx 托管
FROM node:20-alpine AS build
WORKDIR /app
# 同时复制 lock 文件，配合 npm ci 保证依赖版本可复现
COPY package.json package-lock.json ./
RUN npm ci --registry=https://registry.npmmirror.com
COPY . .
RUN npm run build

FROM nginx:1.25-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
