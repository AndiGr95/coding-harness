# Image for running OpenStock's code and tests. Dependencies are installed at
# build time, so the containers can run without network access.
FROM docker.io/library/python:3.12-slim
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
WORKDIR /work
