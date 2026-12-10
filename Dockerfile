# Wenn健康助手 · 容器镜像
# 用法：
#   docker build -t wenn-health .
#   docker run -p 8080:8080 -e LLM_API_KEY=你的key wenn-health
#
# 说明：项目零第三方依赖，基础镜像自带 Python 3.11 即可，无需 pip install。

FROM python:3.11-slim

WORKDIR /app

# 只拷运行必需的文件（不含测试脚本、不含含密钥的 config.json）
COPY app.py ./
COPY engine ./engine
COPY data ./data
COPY web ./web

# 云平台通常注入 PORT；这里给个默认值
ENV PORT=8080 \
    HOST=0.0.0.0 \
    NO_BROWSER=1 \
    LLM_BASE_URL=https://maas-api.cn-huabei-1.xf-yun.com/v2 \
    LLM_MODEL=spark-x2.5-1.7b

EXPOSE 8080

# 模型密钥通过环境变量注入，不写进镜像
CMD ["python", "app.py"]
