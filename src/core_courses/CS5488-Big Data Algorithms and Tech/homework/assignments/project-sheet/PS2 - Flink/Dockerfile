FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
ENV FLINK_HOME=/opt/flink
ENV JAVA_HOME=/usr/lib/jvm/java-21-openjdk-arm64
ENV PATH="${JAVA_HOME}/bin:${FLINK_HOME}/bin:${PATH}"

# 直接配置清华大学 Ubuntu ARM64 镜像
RUN cat > /etc/apt/sources.list.d/ubuntu.sources <<'SOURCES'
Types: deb
URIs: http://mirrors.tuna.tsinghua.edu.cn/ubuntu-ports
Suites: noble noble-updates noble-backports noble-security
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
SOURCES

# 通过国内镜像安装 Java 21 和实验工具
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       openjdk-21-jdk \
       netcat-openbsd \
       procps \
       curl \
       ca-certificates \
       bash \
    && rm -rf /var/lib/apt/lists/*

COPY downloads/flink-2.2.0-bin-scala_2.12.tgz /tmp/flink.tgz

RUN mkdir -p /opt \
    && tar -xzf /tmp/flink.tgz -C /opt \
    && mv /opt/flink-2.2.0 /opt/flink \
    && rm /tmp/flink.tgz

WORKDIR /workspace

CMD ["bash", "-lc", "tail -f /dev/null"]
