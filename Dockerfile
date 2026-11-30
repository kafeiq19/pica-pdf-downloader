# 使用官方 Python 3 基础镜像
FROM python:3.10-slim

# 设置工作目录
WORKDIR /app

# 设置环境变量
ENV PACKAGE_TYPE="False" \
    DELETE_COMIC="True"

# 安装依赖项
RUN pip install --no-cache-dir --progress-bar off requests pillow
RUN pip install --no-cache-dir --progress-bar off img2pdf

COPY src/ /app/src/

# 指定容器启动时执行的命令
CMD ["python", "./src/docker_job.py"]
