#!/bin/sh
set -eu
# 官方入口依次执行所有初始化脚本后再启动主进程。
nginx -t
