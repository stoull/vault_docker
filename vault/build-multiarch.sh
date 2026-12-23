#!/bin/bash
set -e

IMAGE_NAME="stoull/vault-app"
# 新增天气调度器后使用新标签，保留已部署的 0.3 供回退。
TAG="${VAULT_APP_TAG:-0.4}"
CACHE_DIR="${HOME}/buildx-cache/vault-app"

# 确保缓存目录存在
mkdir -p "$CACHE_DIR"

echo "Building multi-arch image for $IMAGE_NAME:$TAG"

# 确保使用正确的构建器
docker buildx create --name multiarch --use --bootstrap 2>/dev/null || true

# 方法A：构建并推送多架构镜像
echo "Building and pushing multi-arch image..."
docker buildx build \
  --platform linux/amd64,linux/arm64 \
  -t "$IMAGE_NAME:$TAG" \
  --cache-to "type=local,dest=$CACHE_DIR,mode=max" \
  --cache-from "type=local,src=$CACHE_DIR" \
  --cache-from "type=registry,ref=$IMAGE_NAME:buildcache" \
  --push .

# 方法B：同时构建本地可用的arm64版本
echo "Building local arm64 version..."
docker buildx build \
  --platform linux/arm64 \
  -t "$IMAGE_NAME:$TAG-arm64" \
  -t "$IMAGE_NAME:latest" \
  --load .

echo "Done!"
echo "Multi-arch image pushed to Docker Hub"
echo "Local arm64 image available as $IMAGE_NAME:$TAG-arm64"

# 验证
echo "Verifying local image:"
docker images | grep $IMAGE_NAME
