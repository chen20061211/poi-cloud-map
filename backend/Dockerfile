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

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
