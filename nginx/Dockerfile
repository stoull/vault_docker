ARG NGINX_BASE_IMAGE=nginx:1.28-alpine
FROM ${NGINX_BASE_IMAGE}

# 创建必要的目录
RUN mkdir -p /usr/share/nginx/www \
             /var/log/nginx \
             /etc/nginx/conf.d \
             /etc/nginx/templates \
             /etc/nginx/certs \
             /etc/nginx/snippets \
             /usr/share/nginx/shared_data/uploads/images

# 运行时按环境渲染，构建不读取宿主机的 conf.d 或证书。
COPY nginx.conf /etc/nginx/nginx.conf
COPY templates/ /opt/vault-nginx/templates/
COPY environments/ /opt/vault-nginx/environments/
COPY snippets/ /etc/nginx/snippets/
COPY render.sh /opt/vault-nginx/render.sh
COPY docker-entrypoint.d/ /docker-entrypoint.d/

RUN chmod +x /docker-entrypoint.d/*.sh

EXPOSE 80 443 8000 8010 9000 8050

CMD ["nginx", "-g", "daemon off;"]
