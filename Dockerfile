# ---- build the dashboard ----
FROM node:20-alpine AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- python runtime (api + worker use the same image) ----
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cryptoquant ./cryptoquant
COPY config.yaml ./
COPY --from=ui /ui/dist ./dashboard
RUN useradd -r -u 10001 cq && chown -R cq /app
USER cq
EXPOSE 8000
CMD ["python", "-m", "cryptoquant.main", "api"]
