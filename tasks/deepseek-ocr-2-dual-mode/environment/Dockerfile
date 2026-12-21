# lmsysorg/sglang:v1.0.0 (linux/amd64 + arm64 index), SGLang 168f85b3a1d85935da845cef2dd7fdd777329db1
FROM lmsysorg/sglang@sha256:02dea624d027bf1ecd8bbab4638b7c8481f8bb90a882c5b187e609c6b7110c97
ENV PYTHONDONTWRITEBYTECODE=1
COPY requirements.lock prepare.py restore.py surfaces.json candidate.yaml model-manifest.json data-manifest.json /opt/ocr-reference/
RUN /opt/sglang/bin/python3 -m pip install --no-cache-dir --index-url=https://pypi.org/simple --require-hashes --only-binary=:all: --no-deps --target=/opt/ocr-reference/judge-site -r /opt/ocr-reference/requirements.lock
RUN /opt/sglang/bin/python3 -I -B /opt/ocr-reference/prepare.py model
RUN /opt/sglang/bin/python3 -I -B /opt/ocr-reference/prepare.py pages
RUN /opt/sglang/bin/python3 -I -B /opt/ocr-reference/prepare.py close
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
WORKDIR /workspace
