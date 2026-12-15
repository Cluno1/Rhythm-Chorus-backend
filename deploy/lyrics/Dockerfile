FROM python:3.13-slim
COPY *.whl /tmp/
RUN echo 'd55300513d9e2e0e034f6fd6b8cf111ba9faf49ba20cc060d67b403c3d356148  /tmp/lingua_language_detector-2.1.1-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl' | sha256sum -c - && python -m pip install --no-cache-dir --no-index /tmp/*.whl
ENV PYTHONDONTWRITEBYTECODE=1 RAYON_NUM_THREADS=1
USER 10001:10001
