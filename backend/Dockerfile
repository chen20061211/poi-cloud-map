FROM python:3.11-slim

WORKDIR /app

# 使用清华 pip 镜像源，加快国内下载速度、避免官方源超时
RUN pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY db ./db
COPY data ./data
COPY scripts ./scripts
COPY tests ./tests

# 以非 root 运行：应用不写系统目录，降低容器被攻破后的横向移动风险。
# 用数字 UID/GID，不依赖镜像里是否存在 adduser/addgroup；chown 让容器内
# 仍可写 __pycache__ / .pytest_cache，便于「docker compose exec backend pytest」。
# 8000 > 1024，普通用户可直接绑定端口。
RUN chown -R 10001:10001 /app
USER 10001:10001

EXPOSE 8000

# P-F3：worker 数由环境变量 UVICORN_WORKERS 控制（默认 1，不盲目调大——
# 每个 worker 各带一个 20 连接的池与一份进程内缓存/限流/抓取槽位，见
# app/core/database.py 文件头的乘法关系说明；先压测确认池排队真是瓶颈再动）。
# 用 sh -c + exec 展开变量：exec 形式 CMD 不展开 ${...}，而 shell 形式又
# 必须 exec 掉 sh 本身，否则 SIGTERM 停在 sh 上、容器停不干净。
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS:-1}"]
