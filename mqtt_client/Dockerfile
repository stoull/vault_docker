# 多阶段构建 Dockerfile for Swift Server Project

# ============================================
# 构建阶段
# ============================================
# FROM swift:5.9 as builder
#swift:6.2-bookworm-slim as builder
# FROM swift:5.10-bookworm AS builder
FROM swift:6.2-bookworm AS builder

# 设置工作目录
WORKDIR /app

# 复制 Package.swift 和 Package.resolved（如果存在）
COPY Package.swift Package.resolved* ./

# 1. 安装编译环境（build-essential）
# RUN apt-get update && apt-get install -y build-essential

# 2. 解析 Swift 依赖
RUN swift package resolve

# 复制源代码
COPY . .

# 构建项目（Release 模式，优化性能）
RUN swift build -c release --static-swift-stdlib

# ============================================
# 运行阶段
# ============================================
# FROM ubuntu:22.04
# FROM alpine:latest
FROM debian:bookworm

LABEL maintainer="Hut <strongwindcarrywater@gmail.com>" \
      author="Hut" \
      version="1.0" \
      description="My custom image with Swift"

# 安装运行时依赖
# RUN apt-get update && apt-get install -y \
#     libcurl4 \
#     libxml2 \
#     libc6 \
#     && rm -rf /var/lib/apt/lists/*

# 创建非 root 用户
RUN useradd -u 1100 -m -s /bin/bash mqtt_client

# 设置工作目录
WORKDIR /app

# 仅创建父目录，日志文件由 Swift 在首次写入时创建。
RUN mkdir -p /app/logs

# 从构建阶段复制编译好的二进制文件
COPY --from=builder /app/.build/release/MQTTServerApp* /app/

# 复制必要的资源文件（如果有）
# COPY --from=builder /app/Public /app/Public
# COPY --from=builder /app/Resources /app/Resources

# 修改文件所有者
RUN chown -R mqtt_client:mqtt_client /app
VOLUME ["/app/logs"]

# 切换到非 root 用户
USER mqtt_client

# 暴露端口（根据你的应用实际端口修改）
EXPOSE 8020

# 启动应用
CMD ["./MQTTServerApp"]

# 使用 shell 形式以便调试
# CMD ["/bin/bash", "-c", "ls -la /app/release/ && echo 'Looking for executable.. .' && find /app/release -type f -executable && exec /app/release/MQTTServerApp"]
