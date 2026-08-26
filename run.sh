#!/bin/bash
set -e

# 切换到脚本所在目录
cd "$(dirname "$0")"

# 激活虚拟环境
source .venv/bin/activate

# 确保数据目录存在
mkdir -p data uploads/products

# 启动服务
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
