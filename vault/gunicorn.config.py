import multiprocessing
import os

# Server socket
bind = f"0.0.0.0:{os.environ.get('PORT', 9090)}"
backlog = 2048

# Worker processes
# workers = multiprocessing.cpu_count() * 2 + 1
workers = multiprocessing.cpu_count()
worker_class = 'sync'
worker_connections = 20 # 1000
timeout = 30
keepalive = 2

# Restart workers after this many requests, to prevent memory leaks
max_requests = 1000
max_requests_jitter = 50

# Logging
accesslog = '-'
# 旧客户端可能在查询参数中传递授权码。只记录路径，省略查询串和 Referer。
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(b)s "%(a)s"'
errorlog = '-'
loglevel = 'info'

# Process naming
proc_name = 'flask_gunicorn'

# Server mechanics
preload_app = True
daemon = False
pidfile = '/tmp/gunicorn.pid'
user = None
group = None
tmp_upload_dir = None

# SSL
keyfile = None
certfile = None
