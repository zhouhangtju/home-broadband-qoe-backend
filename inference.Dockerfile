# ===============================================================
# = 一阶段构建编译环境
# backendv2:v1.0.0-inference
# ===============================================================

FROM python:3.12.7-slim-bookworm  AS build

# ---------------------------------------------------------------
# = 编译环境构建
RUN  sed -i 's/deb.debian.org/mirrors.ustc.edu.cn/g' /etc/apt/sources.list.d/debian.sources \
  && apt update \
  && apt install -y --no-install-recommends \
    build-essential \
    cmake \
    python-dev-is-python3 \
  && rm -rf /var/lib/apt/lists/* /tmp/*



RUN pip config set global.index-url http://10.1.19.116:8081/repository/pypi-all/simple \
  && pip config set global.trusted-host 10.1.19.116 \
  && pip install --no-cache-dir --upgrade pip

# ---------------------------------------------------------------
# = 应用安装
COPY requirements-infer.txt /
RUN pip install --no-cache-dir -r requirements-infer.txt


# ===============================================================
# = 二阶段构建, 仅从构建环境复制内容
# ===============================================================

FROM python:3.12.7-slim-bookworm

# ---------------------------------------------------------------
# = 环境构建
# 安装apt补充包
RUN  sed -i 's/deb.debian.org/mirrors.ustc.edu.cn/g' /etc/apt/sources.list.d/debian.sources \
  && apt update \
  && apt install -y --no-install-recommends \
    logrotate \
    libgomp1 \
    procps \
    vim \
  && rm -rf /tmp/* \
  && rm -rf /var/lib/apt/lists/*

# 从构建阶段复制 python 环境和可执行文件
COPY --from=build /usr/local/lib/python3.12/ /usr/local/lib/python3.12/
COPY --from=build /usr/local/bin/ /usr/local/bin/

# ---------------------------------------------------------------
# = 运行时准备
# 时区同步
RUN rm -f /etc/localtime
RUN ln -s /usr/share/zoneinfo/Asia/Shanghai /etc/localtime && echo 'Asia/Shanghai' > /etc/timezone

# 代码挂载点和工作目录
WORKDIR /app
ENV PYTHONPATH=/app
