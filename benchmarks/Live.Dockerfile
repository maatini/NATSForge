FROM nats:2.11.8-alpine@sha256:71092f77d707a4a81b12aca5096d6b2d2e07ad16aa57c84066940a17af74f61a AS nats
FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34 AS base
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates ripgrep \
    && rm -rf /var/lib/apt/lists/* && useradd --uid 10001 --no-create-home live
WORKDIR /factory
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY agents/ agents/
COPY orchestrator/ orchestrator/
COPY events/ events/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/factory HOME=/tmp LANG=C.UTF-8
USER 10001:10001

FROM base AS runner
COPY --from=nats /usr/local/bin/nats-server /usr/local/bin/nats-server
COPY scripts/live/task.py scripts/live/task.py
LABEL natsforge.live=runner
ENTRYPOINT ["python", "-m", "scripts.live.task"]

FROM base AS judge
COPY scripts/quality/ scripts/quality/
LABEL natsforge.live=judge
ENTRYPOINT ["python", "-c", "import json,sys; from scripts.quality.report import compare; print(json.dumps(compare(json.load(sys.stdin)), allow_nan=False))"]
