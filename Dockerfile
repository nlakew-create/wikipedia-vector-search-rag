# Small image for the one-shot database reader setup. No ML packages.
FROM python:3.12.14-slim-bookworm AS reader-init
WORKDIR /app
COPY requirements.txt ./
RUN grep -E '^PyMySQL==' requirements.txt > reader-requirements.txt \
    && pip install --no-cache-dir -r reader-requirements.txt
COPY src/provision_reader.py ./
CMD ["python", "provision_reader.py"]

# The web interface (src/web/). Built by `docker compose up -d`.
# CPU-only PyTorch, and the embedding model is downloaded at build time,
# so the container starts without internet access.
FROM python:3.12.14-slim-bookworm AS web

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/opt/huggingface

WORKDIR /app

# CPU wheel first, so sentence-transformers does not pull the CUDA build.
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch==2.15.0

# The same pinned versions as requirements.txt (without matplotlib, which
# only the chart script needs), plus the web packages.
COPY requirements.txt requirements-web.txt ./
RUN grep -E '^(PyMySQL|python-dotenv|sentence-transformers)==' requirements.txt > runtime.txt \
    && pip install -r runtime.txt -r requirements-web.txt \
    && rm runtime.txt

COPY src/embedding_model.py src/
RUN python -c "import sys; sys.path.insert(0, 'src'); \
from embedding_model import MODEL_NAME; \
from sentence_transformers import SentenceTransformer; \
SentenceTransformer(MODEL_NAME, device='cpu')"

COPY src/ src/
COPY results/ results/
COPY data/evaluation_questions.json data/
# The app runs as a user without rights to the build files: make what it
# reads readable, whatever the permissions were on the build machine.
RUN chmod -R a+rX src results data

ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1
RUN useradd --system --no-create-home app
USER app

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/ready', timeout=4).status == 200 else 1)"
# serve.py turns uvicorn's proxy-header handling off (rate limit per real
# client address; see src/web/serve.py).
ENV APP_HOST=0.0.0.0 APP_PORT=8000
CMD ["python", "src/web/serve.py"]
